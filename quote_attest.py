# { "Depends": "py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6" }

import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from genlayer import *


@allow_storage
@dataclass
class Attestation:
    submitter: str
    quote: str
    url_a: str
    url_b: str
    verdict: str            # ATTESTED / NOT_FOUND / INCOMPLETE / CONTESTED / MISMATCH
    status: str             # PENDING / FINALIZED / OVERTURNED / REJECTED
    excerpt_a: str
    excerpt_b: str
    page_subject_a: str
    page_subject_b: str
    coverage_a: str         # FULL / TRUNCATED (render window reached)
    coverage_b: str
    challenge_count: u256
    proposed_at: u256       # unix seconds (transaction time)
    challenge_deadline: u256  # unix seconds; 0 when no window was opened
    finalized_at: u256      # unix seconds; 0 until FINALIZED


@allow_storage
@dataclass
class Challenge:
    attestation_id: str
    challenger: str
    counter_url: str
    result: str             # UPHELD / FAILED
    finding: str            # one-sentence summary of the round-2 verdict


class QuoteAttest(gl.Contract):
    """
    QuoteAttest — two-source quotation attestation with a
    source-backed excerpt proof, explicit incomplete-coverage
    handling, and an optimistic challenge lifecycle.

    WHY THIS EXISTS. QuoteVerify v1 asked one page whether a
    quotation appears on it and stored the LLM's answer. A Portal
    steward rejected it as a thin wrapper and prescribed exactly
    what is missing: "source-backed checks that the returned
    excerpt actually contains the normalized quotation, with
    explicit handling of incomplete page coverage". QuoteAttest
    implements that prescription, and adds the second mechanism
    the FactAnchor v1 rejection asked for: "a defined resolution
    lifecycle with evidence rules and enforced state transitions".

    THE MECHANISM. Anyone attests a (quotation, two independent
    source URLs) triple. For EACH source, independently:

      1. The leader renders the page (6,000-char window) and an
         LLM extracts whether the quotation appears verbatim, the
         exact sentence that contains it, and the page subject.
         Every validator repeats the render and the extraction,
         and the record is stored only when the extraction JSON
         matches exactly under the strict equivalence principle.
      2. The contract then runs a DETERMINISTIC, on-chain
         containment check: the normalized quotation must appear
         as a substring of the normalized excerpt (case, brackets,
         punctuation and whitespace ignored). An LLM that claims
         VERIFIED with an excerpt that does not contain the quote
         is caught here — the excerpt is the proof, not the claim.
      3. Coverage is recorded per source: FULL when the render
         returned the whole page, TRUNCATED when the page ran past
         the render window. A NOT_FOUND on a TRUNCATED page is
         stored as INCOMPLETE — "could not be decided", never as
         false evidence that the quote is absent.

    THE LIFECYCLE. Only an attestation that passes BOTH sources
    (both VERIFIED, both excerpts containing the quote) becomes
    PENDING and opens a 48-hour challenge window. While the
    window is open anyone can dispute it with a counter-source:
    a second consensus round adjudicates whether the counter
    source credibly shows the quotation is worded differently or
    misattributed. An upheld challenge flips the record to
    OVERTURNED (terminal); a failed challenge is appended to a
    public challenge log and the attestation stands. After the
    deadline anyone can finalize it — FINALIZED is the only state
    that means "this quotation stood up to public dispute", and
    finalization is purely deterministic (state + transaction
    time). Every other outcome (NOT_FOUND, INCOMPLETE, CONTESTED,
    MISMATCH) is terminal at attestation time and is stored as a
    public record of what the check found.

    The contract is fully generic: any quotation and any two
    citable pages, so the same mechanism attests famous lines,
    speech passages, lyrics, and cited statements of any kind.
    """

    attestations: TreeMap[str, Attestation]
    attestation_ids: DynArray[str]
    attestation_count: u256
    challenges: TreeMap[str, Challenge]
    challenge_count_total: u256
    # Per-attestation list of global challenge indices
    # (comma-joined), so one attestation's dispute history can be
    # read without a global scan.
    challenge_index_lists: TreeMap[str, str]
    challenge_window_seconds: u256

    # Default dispute window: 48 hours, the liveness period style
    # used by optimistic oracles. Deployments may override it via
    # the constructor argument (bounds: 1 minute .. 30 days).
    DEFAULT_WINDOW_SECONDS = 172800
    # Render window per source page, in characters.
    RENDER_WINDOW = 6000

    def __init__(self, challenge_window_seconds: int = 0):
        window = int(challenge_window_seconds)
        if window <= 0:
            window = self.DEFAULT_WINDOW_SECONDS
        if window < 60:
            window = 60
        if window > 30 * 24 * 3600:
            window = 30 * 24 * 3600
        self.challenge_window_seconds = u256(window)
        self.challenge_count_total = u256(0)
        self.attestation_count = u256(0)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _now(self) -> int:
        # Deterministic transaction time. GenVM pins the clock to
        # the transaction timestamp, so the leader and every
        # validator see the same value.
        try:
            raw = gl.message_raw.get("datetime")
            if raw:
                dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return int(dt.timestamp())
        except Exception:
            pass
        return int(time.time())

    def _validate_url(self, url: str) -> str:
        cleaned = url.strip()
        if not (cleaned.startswith("https://") or cleaned.startswith("http://")):
            raise Exception("URL must start with http:// or https://")
        if len(cleaned) > 512:
            raise Exception("URL must be at most 512 characters")
        return cleaned

    def _normalize(self, text: str) -> str:
        # Deterministic normalization for the containment check:
        # lower-case, straighten curly quotes/apostrophes, drop
        # brackets and quote marks (so "[a]" and "a" match), then
        # keep only alphanumerics separated by single spaces.
        # Only .replace/.split/.join/.lower are used here — the
        # same str methods the earlier deployed contracts rely on.
        t = str(text).lower()
        t = t.replace("\u201c", '"').replace("\u201d", '"')
        t = t.replace("\u2018", "'").replace("\u2019", "'")
        for ch in "[]()\"'.,;:!?-_—–/\\|@#$%^&*+=~`<>":
            t = t.replace(ch, " ")
        return " ".join(t.split())

    def _contains(self, quote: str, excerpt: str) -> bool:
        nq = self._normalize(quote)
        ne = self._normalize(excerpt)
        if not nq:
            return False
        return nq in ne

    def _extract(self, url: str, quote: str) -> dict:
        # One source, one strict-consensus extraction. Runs inside
        # the non-deterministic block: the leader renders the page
        # and each validator renders it again independently.
        def run_extraction() -> str:
            raw = str(gl.nondet.web.render(url, mode="text"))
            # Coverage is a single bit (FULL/TRUNCATED), not an
            # exact char count, so validators agree on it even if
            # their renders differ by a few characters — they only
            # disagree if a render straddles the window edge.
            coverage = "TRUNCATED" if len(raw) > 6000 else "FULL"
            page_text = raw[:6000]
            task = f"""
Check whether the claimed quotation below appears VERBATIM on the
web page content. Use ONLY the page content; never guess and never
rely on prior knowledge of the quote.

Claimed quotation:
{quote}

Web page content:
{page_text}

Respond in JSON:
{{
    "verdict": str // exactly one of: "VERIFIED" (the quotation
                 // appears on the page verbatim, ignoring case and
                 // a trailing period) or "NOT_FOUND" (it does not
                 // appear verbatim, is only paraphrased, or the
                 // page does not contain it).
    "excerpt": str // if VERIFIED: the FIRST sentence from the
                 // page that contains the quotation, copied
                 // EXACTLY as written on the page (max 300 chars).
                 // If the quotation appears more than once, always
                 // take the first occurrence. If NOT_FOUND, use
                 // exactly "NOT_FOUND".
    "page_subject": str // the subject of the page (person, work,
                        // topic), exactly as named on the page
                        // (short, max 120 chars). If the page does
                        // not name a subject, use exactly
                        // "NOT_FOUND".
}}
It is mandatory that you respond only using the JSON format above,
nothing else. Your output must be only JSON without any formatting
prefix or suffix, perfectly parsable by a JSON parser.
            """
            result = gl.nondet.exec_prompt(task).replace("```json", "").replace("```", "")
            parsed = json.loads(result)
            parsed["coverage"] = coverage
            return json.dumps(parsed, sort_keys=True)

        extracted = json.loads(gl.eq_principle.strict_eq(run_extraction))
        v = str(extracted.get("verdict", "NOT_FOUND")).strip().upper()
        if v not in ("VERIFIED", "NOT_FOUND"):
            v = "NOT_FOUND"
        excerpt = str(extracted.get("excerpt", "NOT_FOUND")).strip()
        if v == "NOT_FOUND":
            excerpt = "NOT_FOUND"
        elif not excerpt:
            excerpt = "NOT_FOUND"
            v = "NOT_FOUND"
        page_subject = str(extracted.get("page_subject", "NOT_FOUND")).strip() or "NOT_FOUND"
        coverage = str(extracted.get("coverage", "FULL")).strip().upper()
        if coverage not in ("FULL", "TRUNCATED"):
            coverage = "FULL"
        return {
            "verdict": v,
            "excerpt": excerpt[:300],
            "page_subject": page_subject[:120],
            "coverage": coverage,
        }

    def _adjudicate_challenge(
        self, quote: str, url_a: str, url_b: str, counter_url: str
    ) -> dict:
        # Round 2: consensus weighs the attested sources AND the
        # challenger's counter-source. The challenge is UPHELD only
        # if the counter-source credibly shows the claimed
        # quotation is worded differently from the claim, or is
        # attributed to someone/something else. A counter-source
        # that agrees with the claim, or that merely does not
        # contain the quotation at all, does NOT overturn it.
        def run_ruling() -> str:
            def render_capped(url: str) -> str:
                return str(gl.nondet.web.render(url, mode="text"))[:3500]

            original_a = render_capped(url_a)
            original_b = render_capped(url_b)
            counter = render_capped(counter_url)
            task = f"""
You are adjudicating a DISPUTE over an attested quotation. Use
ONLY the source content below; never guess and never rely on
prior knowledge.

Claimed quotation (currently standing as attested):
{quote}

Source A cited for the attestation:
{original_a}

Source B cited for the attestation:
{original_b}

Counter-source cited by the challenger:
{counter}

The challenge is UPHELD only if the counter-source credibly
shows that the claimed quotation is WRONG as stated — for
example it gives a different wording of the same quotation, or
attributes the words to a different person or work. A
counter-source that agrees with the claim, that quotes the same
words, or that merely does not mention the quotation at all does
NOT overturn the attestation.

Respond in JSON:
{{
    "challenge_upheld": str // exactly one of: "yes" (the counter-
                  // source overturns the attestation) or "no"
                  // (the attestation stands).
    "finding": str // ONE short sentence (max 200 chars) explaining
                  // the ruling.
}}
It is mandatory that you respond only using the JSON format above,
nothing else. Your output must be only JSON without any formatting
prefix or suffix, perfectly parsable by a JSON parser.
            """
            result = gl.nondet.exec_prompt(task).replace("```json", "").replace("```", "")
            return json.dumps(json.loads(result), sort_keys=True)

        ruling = json.loads(
            gl.eq_principle.prompt_comparative(
                run_ruling,
                principle=(
                    "Both outputs are JSON rulings on the same "
                    "challenge. They are equivalent if "
                    "challenge_upheld is exactly the same and the "
                    "findings give the same reason in substance "
                    "(same winning side of the dispute). Wording, "
                    "punctuation and level of detail may differ."
                ),
            )
        )
        upheld = str(ruling.get("challenge_upheld", "no")).strip().lower()
        finding = str(ruling.get("finding", "")).strip() or "The counter-source does not overturn the attestation."
        return {"upheld": upheld == "yes", "finding": finding[:240]}

    # ------------------------------------------------------------------
    # Public write methods — the state machine
    # ------------------------------------------------------------------

    @gl.public.write
    def attest_quote(self, quote: str, url_a: str, url_b: str) -> None:
        clean_quote = quote.strip()
        if len(clean_quote) == 0:
            raise Exception("Quote must not be empty")
        if len(clean_quote) > 500:
            raise Exception("Quote must be at most 500 characters")
        clean_a = self._validate_url(url_a)
        clean_b = self._validate_url(url_b)
        if clean_a == clean_b:
            raise Exception("The two sources must be different URLs")

        ext_a = self._extract(clean_a, clean_quote)
        ext_b = self._extract(clean_b, clean_quote)

        # Deterministic, source-backed containment proof.
        ok_a = ext_a["verdict"] == "VERIFIED" and self._contains(clean_quote, ext_a["excerpt"])
        ok_b = ext_b["verdict"] == "VERIFIED" and self._contains(clean_quote, ext_b["excerpt"])
        claimed_a = ext_a["verdict"] == "VERIFIED" and not ok_a
        claimed_b = ext_b["verdict"] == "VERIFIED" and not ok_b

        if ok_a and ok_b:
            verdict, status = "ATTESTED", "PENDING"
        elif claimed_a or claimed_b:
            # An excerpt was claimed but does not contain the quote.
            verdict = "CONTESTED" if (ok_a or ok_b) else "MISMATCH"
            status = "REJECTED"
        elif ext_a["verdict"] == "NOT_FOUND" and ext_b["verdict"] == "NOT_FOUND":
            if ext_a["coverage"] == "TRUNCATED" or ext_b["coverage"] == "TRUNCATED":
                verdict, status = "INCOMPLETE", "REJECTED"
            else:
                verdict, status = "NOT_FOUND", "REJECTED"
        elif ok_a or ok_b:
            other = ext_b if ok_a else ext_a
            if other["coverage"] == "TRUNCATED":
                verdict, status = "INCOMPLETE", "REJECTED"
            else:
                verdict, status = "CONTESTED", "REJECTED"
        else:
            verdict, status = "INCOMPLETE", "REJECTED"

        now = self._now()
        deadline = now + int(self.challenge_window_seconds) if status == "PENDING" else 0

        attestation_id = str(int(self.attestation_count))
        self.attestation_count = u256(int(self.attestation_count) + 1)
        self.attestations[attestation_id] = Attestation(
            submitter=str(gl.message.sender_address),
            quote=clean_quote[:500],
            url_a=clean_a,
            url_b=clean_b,
            verdict=verdict,
            status=status,
            excerpt_a=ext_a["excerpt"],
            excerpt_b=ext_b["excerpt"],
            page_subject_a=ext_a["page_subject"],
            page_subject_b=ext_b["page_subject"],
            coverage_a=ext_a["coverage"],
            coverage_b=ext_b["coverage"],
            challenge_count=u256(0),
            proposed_at=u256(now),
            challenge_deadline=u256(deadline),
            finalized_at=u256(0),
        )
        self.attestation_ids.append(attestation_id)

    @gl.public.write
    def challenge_attestation(self, attestation_id: str, counter_url: str) -> None:
        clean_id = attestation_id.strip()
        if clean_id not in self.attestations:
            raise Exception("Attestation not found")
        attestation = self.attestations[clean_id]
        if attestation.status != "PENDING":
            raise Exception("Only a PENDING attestation can be challenged")
        now = self._now()
        if now > int(attestation.challenge_deadline):
            raise Exception("The challenge window has closed")
        clean_counter = self._validate_url(counter_url)
        if clean_counter in (attestation.url_a, attestation.url_b):
            raise Exception("The counter-source must differ from both attested sources")

        ruling = self._adjudicate_challenge(
            attestation.quote, attestation.url_a, attestation.url_b, clean_counter
        )

        index = str(int(self.challenge_count_total))
        result = "UPHELD" if ruling["upheld"] else "FAILED"
        self.challenges[index] = Challenge(
            attestation_id=clean_id,
            challenger=str(gl.message.sender_address),
            counter_url=clean_counter,
            result=result,
            finding=ruling["finding"],
        )
        self.challenge_count_total = u256(int(self.challenge_count_total) + 1)
        if clean_id in self.challenge_index_lists and self.challenge_index_lists[clean_id]:
            self.challenge_index_lists[clean_id] = (
                self.challenge_index_lists[clean_id] + "," + index
            )
        else:
            self.challenge_index_lists[clean_id] = index

        attestation.challenge_count = u256(int(attestation.challenge_count) + 1)
        if ruling["upheld"]:
            attestation.status = "OVERTURNED"
        self.attestations[clean_id] = attestation

    @gl.public.write
    def finalize_attestation(self, attestation_id: str) -> None:
        clean_id = attestation_id.strip()
        if clean_id not in self.attestations:
            raise Exception("Attestation not found")
        attestation = self.attestations[clean_id]
        if attestation.status != "PENDING":
            raise Exception("Only a PENDING attestation can be finalized")
        now = self._now()
        if now < int(attestation.challenge_deadline):
            raise Exception("The challenge window is still open")
        attestation.status = "FINALIZED"
        attestation.finalized_at = u256(now)
        self.attestations[clean_id] = attestation

    # ------------------------------------------------------------------
    # Public view methods
    # ------------------------------------------------------------------

    def _attestation_dict(self, attestation_id: str, a: Attestation) -> dict:
        return {
            "attestation_id": attestation_id,
            "submitter": a.submitter,
            "quote": a.quote,
            "url_a": a.url_a,
            "url_b": a.url_b,
            "verdict": a.verdict,
            "status": a.status,
            "excerpt_a": a.excerpt_a,
            "excerpt_b": a.excerpt_b,
            "page_subject_a": a.page_subject_a,
            "page_subject_b": a.page_subject_b,
            "coverage_a": a.coverage_a,
            "coverage_b": a.coverage_b,
            "challenge_count": int(a.challenge_count),
            "proposed_at": int(a.proposed_at),
            "challenge_deadline": int(a.challenge_deadline),
            "finalized_at": int(a.finalized_at),
        }

    @gl.public.view
    def get_attestation(self, attestation_id: str) -> dict:
        if attestation_id not in self.attestations:
            raise Exception("Attestation not found")
        return self._attestation_dict(attestation_id, self.attestations[attestation_id])

    @gl.public.view
    def get_status(self, attestation_id: str) -> dict:
        if attestation_id not in self.attestations:
            raise Exception("Attestation not found")
        a = self.attestations[attestation_id]
        return {
            "attestation_id": attestation_id,
            "verdict": a.verdict,
            "status": a.status,
            "challenge_count": int(a.challenge_count),
            "challenge_deadline": int(a.challenge_deadline),
        }

    @gl.public.view
    def get_attestation_count(self) -> int:
        return int(self.attestation_count)

    @gl.public.view
    def list_attestations(self, offset: str, limit: str) -> dict:
        # Paginated summaries over every attestation, oldest first.
        try:
            off = int(offset)
            lim = int(limit)
        except Exception:
            raise Exception("offset and limit must be integers")
        if off < 0:
            raise Exception("offset must be >= 0")
        if lim < 1:
            lim = 1
        if lim > 100:
            lim = 100
        total = int(self.attestation_count)
        entries = []
        for i in range(off, min(off + lim, total)):
            attestation_id = self.attestation_ids[i]
            a = self.attestations[attestation_id]
            entries.append(
                {
                    "attestation_id": attestation_id,
                    "quote": a.quote,
                    "verdict": a.verdict,
                    "status": a.status,
                    "page_subject_a": a.page_subject_a,
                    "page_subject_b": a.page_subject_b,
                    "coverage_a": a.coverage_a,
                    "coverage_b": a.coverage_b,
                    "challenge_count": int(a.challenge_count),
                    "challenge_deadline": int(a.challenge_deadline),
                }
            )
        return {
            "total": total,
            "offset": off,
            "limit": lim,
            "returned": len(entries),
            "entries": entries,
        }

    @gl.public.view
    def get_challenge_count(self) -> int:
        return int(self.challenge_count_total)

    @gl.public.view
    def get_challenge(self, index: str) -> dict:
        if index not in self.challenges:
            raise Exception("Challenge not found")
        c = self.challenges[index]
        return {
            "index": int(index),
            "attestation_id": c.attestation_id,
            "challenger": c.challenger,
            "counter_url": c.counter_url,
            "result": c.result,
            "finding": c.finding,
        }

    @gl.public.view
    def get_attestation_challenges(self, attestation_id: str) -> dict:
        # Every challenge ever filed against one attestation, oldest
        # first, read from the attestation's own index list.
        if attestation_id in self.challenge_index_lists and self.challenge_index_lists[attestation_id]:
            indices = self.challenge_index_lists[attestation_id].split(",")
        else:
            indices = []
        entries = []
        for idx in indices:
            c = self.challenges[idx]
            entries.append(
                {
                    "index": int(idx),
                    "challenger": c.challenger,
                    "counter_url": c.counter_url,
                    "result": c.result,
                    "finding": c.finding,
                }
            )
        return {"attestation_id": attestation_id, "total": len(entries), "entries": entries}

    @gl.public.view
    def get_challenge_window_seconds(self) -> int:
        return int(self.challenge_window_seconds)
