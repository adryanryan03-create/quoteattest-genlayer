# QuoteAttest — Two-Source Quotation Attestation by Consensus

An Intelligent Contract on GenLayer StudioNet that turns "this quote
really appears on these pages" into a consensus-verified on-chain
verdict — with a source-backed excerpt proof, explicit
incomplete-coverage handling, and an optimistic challenge lifecycle.

## Live deployment

- Contract: `0x31C8BBdFC75464a1E57197917FbfE6D79ABba400` (StudioNet)
- Explorer: https://explorer-studio.genlayer.com/address/0x31C8BBdFC75464a1E57197917FbfE6D79ABba400
- Studio import: https://studio.genlayer.com/?import-contract=0x31C8BBdFC75464a1E57197917FbfE6D79ABba400
- Deploy tx: `0xc7862e3085c679e365c5c2536333656ca73dd149bb9f3adbfccbd87c95db1d55`

## Why this exists

QuoteVerify v1 asked one page whether a quotation appears on it and
stored the LLM's answer. A Portal steward rejected it as a thin
wrapper and prescribed exactly what was missing: *"source-backed
checks that the returned excerpt actually contains the normalized
quotation, with explicit handling of incomplete page coverage"*.
QuoteAttest implements that prescription, and adds the second
mechanism the FactAnchor v1 rejection asked for: *"a defined
resolution lifecycle with evidence rules and enforced state
transitions"*.

## The mechanism

Anyone attests a `(quotation, two independent source URLs)` triple
with `attest_quote(quote, url_a, url_b)`. For **each** source,
independently:

1. The leader renders the page (6,000-char window) and an LLM
   extracts whether the quotation appears verbatim, the exact
   sentence that contains it, and the page subject. Every validator
   repeats the render and the extraction, and the record is stored
   only when the extraction JSON matches exactly under the strict
   equivalence principle (`gl.eq_principle.strict_eq`).
2. The contract then runs a **deterministic, on-chain containment
   check**: the normalized quotation must appear as a substring of
   the normalized excerpt (case, brackets, punctuation and
   whitespace ignored). An LLM that claims VERIFIED with an excerpt
   that does not contain the quote is caught here — the excerpt is
   the proof, not the claim.
3. **Coverage is recorded per source**: `FULL` when the render
   returned the whole page, `TRUNCATED` when the page ran past the
   render window. A `NOT_FOUND` on a `TRUNCATED` page is stored as
   `INCOMPLETE` — "could not be decided", never as false evidence
   that the quote is absent.

## The lifecycle

Only an attestation that passes **both** sources (both VERIFIED,
both excerpts containing the quote) becomes `PENDING` and opens a
48-hour challenge window (`challenge_window_seconds`, set at
deployment). While the window is open anyone can dispute it with a
counter-source via `challenge_attestation(id, counter_url)`: a
second consensus round (`gl.eq_principle.prompt_comparative`)
adjudicates whether the counter-source credibly shows the quotation
is worded differently or misattributed. An upheld challenge flips
the record to `OVERTURNED` (terminal); a failed challenge is
appended to a public challenge log and the attestation stands.
After the deadline anyone can call `finalize_attestation(id)` —
`FINALIZED` is the only state that means "this quotation stood up
to public dispute", and finalization is purely deterministic (state
+ transaction time). Every other outcome (`NOT_FOUND`,
`INCOMPLETE`, `CONTESTED`, `MISMATCH`) is terminal at attestation
time and is stored as a public record of what the check found.

## Contract API

Writes:

- `attest_quote(quote, url_a, url_b)` — two-source attestation;
  the two URLs must differ.
- `challenge_attestation(attestation_id, counter_url)` — dispute a
  `PENDING` attestation inside its challenge window; the
  counter-source must differ from both attested sources.
- `finalize_attestation(attestation_id)` — lock a `PENDING`
  attestation as `FINALIZED` after its deadline.

Views (ids are strings):

- `get_attestation(attestation_id)` — full record.
- `get_status(attestation_id)` — verdict / status / challenge
  count / deadline.
- `get_attestation_count()` — number of attestations.
- `list_attestations(offset, limit)` — paginated summaries.
- `get_challenge_count()`, `get_challenge(index)`,
  `get_attestation_challenges(attestation_id)` — the public
  challenge log.
- `get_challenge_window_seconds()`.

## Seeded records (verified on-chain)

See [TESTING.md](TESTING.md) for the seed transactions and the
read-back verification.

## How it differs from the earlier contracts

- **FactAnchor** — anchors a fact + checks a claim against one
  page. QuoteAttest attests a verbatim quotation against **two**
  pages, with a deterministic containment proof on the excerpt.
- **CrossCheck** — corroborates a claim across two sources.
  QuoteAttest does not corroborate a claim; it proves a quotation
  is present verbatim, with excerpt-level evidence and a
  challenge lifecycle.
- **QuoteVerify v1** — one page + LLM verdict stored as-is.
  QuoteAttest adds the second source, the on-chain containment
  check, `INCOMPLETE` coverage handling, and
  propose → challenge → finalize.
- **EventVerify v2** — adversarial outcome resolution for events
  (its propose → challenge → finalize state machine is the model
  for QuoteAttest's lifecycle). QuoteAttest applies the same
  optimistic pattern to a different object — verbatim quotations
  with excerpt proofs — instead of event outcomes.
- **DropCheck** — airdrop terms + recheck history. QuoteAttest
  has no recheck; its second act is the public challenge, not a
  re-verification.

## Tech

- Python contract for GenLayer (`py-genlayer`), deployed on
  StudioNet with `genlayer-js` 2.0.0.
- Uses only the correct APIs: `gl.nondet.web.render(url,
  mode="text")`, `gl.nondet.exec_prompt`,
  `gl.eq_principle.strict_eq`, `gl.eq_principle.prompt_comparative`.
