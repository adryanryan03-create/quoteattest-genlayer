# QuoteAttest — Testing & On-Chain Verification

All transactions on GenLayer StudioNet, from the agent wallet
`0x14efcb4206fd242495935b3ebe40a41defb33cf6`, with the fee preset
from `genlayer estimate-fees --json`. Every write below reached
`FINALIZED / FINISHED_WITH_RETURN` unless noted otherwise. Reads
were verified afterwards with `genlayer-js` (`get_attestation`,
`list_attestations`, `get_attestation_challenges`, string ids).

Canonical deployment: **`0x31C8BBdFC75464a1E57197917FbfE6D79ABba400`**
(Explorer: https://explorer-studio.genlayer.com/address/0x31C8BBdFC75464a1E57197917FbfE6D79ABba400)

## Deploy

| Action | Tx |
| --- | --- |
| Deploy (challenge window 172800 s = 48 h) | `0xc7862e3085c679e365c5c2536333656ca73dd149bb9f3adbfccbd87c95db1d55` |

Sanity reads right after deploy: `get_challenge_window_seconds()` =
172800, `get_attestation_count()` = 0.

Note: an earlier deployment (`0xE4D8CDbfC555fAD8D5A2564AA4C7bcE520fBb096`,
deploy tx `0xec0670a5c4a878d82e2a1143020b963df736799bfdb98dbf98d9f1b61545dab9`)
was superseded before any successful seed: its two first seeds failed
(see "Failures found while testing" below) and the code was fixed
(`_normalize` without `str.isalnum`, u256 counter instead of
`len(DynArray)`, "FIRST sentence" excerpt pin). The v1 address holds
no records and is not the canonical deployment.

## Seeded attestations

| # | Quote | Sources | Tx | Result |
| --- | --- | --- | --- | --- |
| 0 | "That's one small step for [a] man, one giant leap for mankind." | en.wikipedia.org/wiki/One_small_step_for_man + en.wikiquote.org/wiki/Apollo_11 | `0x3192324de7c30f114c2fed2c72c80b3d8e686ba3ea435f2b3896efe8f2edbe9d` | **INCOMPLETE** — coverage TRUNCATED on both sources, excerpts NOT_FOUND |
| 1 | "That's one small step for a man, one giant leap for mankind." (no brackets) | same two pages | `0xb420da77c26e9bb8cd397036712e0bd0112f411e6242bb793b069224ecf0fa21` | **INCOMPLETE** — same: TRUNCATED / TRUNCATED, excerpts NOT_FOUND |
| 2 | "I have a dream" | en.wikipedia.org/wiki/I_Have_a_Dream + en.wikiquote.org/wiki/Martin_Luther_King_Jr. | `0x4034de01688bf302e95b43da8d6473f30c2ea410b915b3bd3e1aa629ef4efba8` | **INCOMPLETE** — excerpt A is the page title "I Have a Dream" (containment passes on that side), excerpt B NOT_FOUND + TRUNCATED |
| 3 | "Ask not what your country can do for you, ask what you can do for your country." | en.wikipedia.org/wiki/Inaugural_address_of_John_F._Kennedy + en.wikiquote.org/wiki/John_F._Kennedy | `0xb86533f4621d2aa4d7e1ffc4af703d7358b8cf84e0d7a10898f349fbe0ef464b` | **INCOMPLETE** — TRUNCATED / TRUNCATED, excerpts NOT_FOUND |
| 4 | "I have a dream" | **simple.wikipedia.org/wiki/I_Have_a_Dream + simple.wikipedia.org/wiki/Martin_Luther_King_Jr.** | `0x3f22aabc2a20104ff80e437c68c10963e5a9577fed0794862c34fc55be280d4a` | **ATTESTED / PENDING** — coverage FULL / TRUNCATED; excerpt B is a real sentence: "King also helped to organize the 1963 March on Washington, where he delivered his \"I Have a Dream\" speech."; challenge deadline 1796784989 (~48 h) |

Records #0–#3 are the mechanism working as designed, not failures:
the StudioNet render of the English Wikipedia/Wikiquote pages runs
past the 6,000-char window before the quoted sentence, so the
contract records INCOMPLETE ("could not be decided") instead of a
false NOT_FOUND. Simple Wikipedia's shorter pages render inside the
window — that is why #4 attested.

## Challenge (live)

| Action | Tx | Result |
| --- | --- | --- |
| `challenge_attestation("4", "https://en.wikipedia.org/wiki/Martin_Luther_King_Jr.")` | `0xf2a3f9c9e61940e7372e7fbc1ecaebcce26727d4df728c56d93102d513207755` | **FAILED** — attestation #4 stays PENDING, `challenge_count` 1 |

`get_challenge("0")`:
`{attestation_id: "4", challenger: "0x14Ef…", counter_url:
"https://en.wikipedia.org/wiki/Martin_Luther_King_Jr.", result:
"FAILED", finding: "The counter-source itself states King
delivered his 'I Have a Dream' speech at the 1963 March on
Washington, agreeing with rather than overturning the
attestation."}`

The round-2 consensus correctly ruled that a counter-source which
agrees with the attestation does not overturn it. Finalization
(`finalize_attestation("4")`) can only run after the challenge
deadline (1796784989); it was not attempted in this run.

## Failures found while testing

- **FDR seed (v2 contract):** `attest_quote` with Wikiquote
  Franklin D. Roosevelt + Wikipedia First inauguration ended
  `VALIDATORS_TIMEOUT / FINISHED_WITH_ERROR`, tx
  `0xcbe3af130a24715be376a313c31c0c47e5b7e5133b7a532833d3a68a00c47ff5`.
  No record was stored. The leader receipt shows the GenVM crashed
  because the StudioNet render service failed that URL
  (`studio-webdriver:4444/render?url=...wikiquote.org/wiki/Franklin_D._Roosevelt`
  — "error sending request for url"). Infrastructure failure, not a
  contract bug; the FDR seed was not retried (its INCOMPLETE
  outcome was already demonstrated by records #0–#3).
- **v1 contract seeds:** Armstrong attest `0x7268f34338a6450d6d3576c3d2034daf21c9f65a243b0108fc0a4df87c0f9a40`
  CANCELED (`max_recovery_cycles_exceeded`, NO_MAJORITY); FDR attest
  `0x733039be905ae354b6ef3b4f6b033126e617b9d2bdb3e66ba9477713233013f9`
  stuck ACCEPTED/FINISHED_WITH_ERROR (same render-service crash on
  the FDR URL). The v1 code also used two constructs unproven in
  the GenVM (`str.isalnum()`, `len()` on a DynArray in a write);
  both were removed in the v2 code. The v1 deployment was abandoned.
- **Render shift (2026-12-07 probe):** the older QuoteVerify
  contract re-checked the Armstrong line on Wikiquote Neil
  Armstrong (tx `0x8112ba8982fb3deb5ecf2638765b18797c182bea46c6522d5a16e1b38fb6d03c`,
  record #2) and stored NOT_FOUND — the same page + quote that
  VERIFIED on 2026-11-30. The StudioNet render of that page no
  longer carries the line inside the 6,000-char window. This is
  exactly the failure mode QuoteAttest's INCOMPLETE verdict and
  two-source design exist to handle.

## Read-back verification (after all seeds)

- `get_attestation_count()` = 5
- `list_attestations("0", "10")` = 5 entries: #0–#3 INCOMPLETE /
  REJECTED, #4 ATTESTED / PENDING with `challenge_count` 1
- `get_attestation("4")` = ATTESTED, PENDING, deadline 1796784989,
  coverage FULL / TRUNCATED
- `get_attestation_challenges("4")` = 1 entry, result FAILED
- `get_challenge_count()` = 1

## How to verify yourself

1. Open the explorer link above and confirm the contract address
   and the transactions listed here.
2. In GenLayer Studio (studio.genlayer.com/contracts), run
   `get_attestation` with `"4"` (string id) and
   `get_attestation_challenges` with `"4"` — the ATTESTED record
   and its FAILED challenge are on-chain.
3. To attest a new quotation, run `attest_quote` with the quote and
   two different source URLs. Short pages (e.g. Simple Wikipedia)
   attest most reliably inside the 6,000-char render window.
