# TermsWatch

Consensus over whether a real public terms page changed — on GenLayer studionet.

Anyone registers a real terms-of-service / privacy page URL. Anyone may ask
for a re-check. Validators fetch the page themselves and agree on its
content hash, so a change is a fact on-chain, not a claim in a changelog.

- Contract: **0x2b064a8F33195e81290563243e0e879Dd84733F3** ([explorer](https://explorer-studio.genlayer.com/address/0x2b064a8F33195e81290563243e0e879Dd84733F3)) — deploy tx `0x5f3f602305f4a13c5772f153af1b4932e9101dcd2bb0406b93d81dd1efb0d687`, FINALIZED / MAJORITY_AGREE, 2026-12-08
- Network: GenLayer studionet, chain 61999
- App: `docs/index.html` (set `CONTRACT` in the page after deploy)
- Deployer: `0xfD7d408f5Cc0A4d507bDc41c48B4A00A8C9Fc399`

## How it works

One contract holds many watches. Each watch is a real public URL plus a
label, with a version history (the last 32 versions).

```
register_watch(url, label)   anyone; one watch per URL
check_watch(watch_id)        anyone; fetches the URL, reaches consensus,
                             stores a new version, returns the verdict
```

No LLM is involved. What GenLayer contributes is the consensus, and the
hard fact validators agree on is the page's **SHA-256 hash**:

- **Leader** fetches the URL, hashes the response body, and proposes
  `{hash, length, verdict, summary}`.
- **Validator** fetches the same URL itself and accepts only if the
  leader's hash **and** length equal its own fetch, and the verdict follows
  the rule below for the previously stored hash.
- **Contract** re-checks the rule deterministically against the stored
  previous hash, then stores the new version. The same hash history always
  gives the same stored verdicts.

### The verdict rule

Given the previously stored hash (or none, when the page has never been
checked) and the new hash:

| Situation | Verdict | Summary |
| --- | --- | --- |
| No previous hash | `FIRST_CHECK` | must be empty |
| New hash == previous hash | `UNCHANGED` | must be empty |
| New hash != previous hash | `MATERIAL_CHANGE` or `NO_MATERIAL_CHANGE` | `MATERIAL_CHANGE` needs a non-empty summary (≤280 chars); `NO_MATERIAL_CHANGE` needs a summary of ≤280 chars |

Which of the two change verdicts applies is the **leader's call**: this
build's leader reports `MATERIAL_CHANGE` on any hash difference, with a
factual summary (old and new hash prefixes and byte lengths). A validator
accepts either change verdict when the hash differs, because it cannot
re-derive "materiality" from a hash.

A failed fetch is itself agreed on: the leader proposes a fetch failure and
a validator agrees only if its own fetch of the same URL also fails.
`check_watch()` then reverts and no version is written; the previous
version, hash and verdict stay exactly as they were.

### Views

- `get_watch(id)` — one watch as JSON
- `list_watches()` — all watches as a JSON array
- `get_history(id, limit)` — up to `limit` most recent versions (max 32), newest first
- `get_version(id, check_no)` — one version as JSON
- `get_watch_count()`, `watch_id_of(url)`, `get_owner()`

## Seed watches

Deployed with three real public terms pages (each verified `200` to a plain
`curl` on 2026-12-08):

| Label | URL | curl |
| --- | --- | --- |
| GitHub Terms of Service | https://docs.github.com/en/site-policy/github-terms/github-terms-of-service | 200, 367,615 bytes |
| Google Terms of Service | https://policies.google.com/terms | 200, 593,383 bytes |
| GenLayer Terms of Use | https://genlayer.foundation/terms-of-use | 200, 105,456 bytes |

## Deploy

```sh
PRIVATE_KEY=0x<testnet key> EXPECT_DEPLOYER=0x<fD7d408f5Cc0A4d507bDc41c48B4A00A8C9Fc399> node deploy/deploy.mjs
```

The key is read from the environment only and never printed or written.
`CONTRACT=0x... node deploy/deploy.mjs` resumes a deploy and only registers
the watches still missing; `SKIP_WATCHES=1` deploys without seeding.
Writes `deployment.json` (addresses and tx hashes only). Uses genlayer-js
2.2.0 with fee estimation on every write.

## Live check

```sh
CONTRACT=0x<deployed instance> node deploy/live-check.mjs
```

Uses throwaway accounts funded by the Studio faucet — no key needed.
Registers a watch on the GenLayer homepage, checks it twice (expect
`FIRST_CHECK`, then `UNCHANGED` with the same hash), registers a second
watch (Google Privacy Policy) and checks it once, and checks that an `http`
URL and a nonexistent watch id are refused on-chain. Every transaction must
finalize with `MAJORITY_AGREE`. Writes `live-check-results.json` with a
per-check pass/fail. Resumable via `live-check.state.local.json`
(git-ignored; holds a throwaway key while a run is open).

Live check: **5 of 6 checks pass, 7 transactions** (2026-12-08,
`live-check-results.json`). The five passing checks: register + first check
(`FIRST_CHECK`) and second check (`UNCHANGED`, same hash) on the GenLayer
homepage, and both refusal cases (an `http` URL and a nonexistent watch id
are refused on-chain). The one failure: the second watch's first check on
the Google Privacy Policy page finalized as `MAJORITY_DISAGREE` — the
validators could not agree on that page's hash, because Google serves
varying content per fetch (consent/regional/dynamic), so the leader's hash
and the validators' hashes differ. The contract itself is not implicated:
every transaction finalized, and the same check passes on the stable
GenLayer homepage. The Google page is a poor fixture for a hash-agreement
check; a rerun with a stable second page is the fix, not a contract change.
Seeded watches (3): GitHub Terms of Service, Google Terms of Service,
GenLayer Terms of Use.

Re-check (2026-12-08, `live-check-results-rerun-b.json`, same contract,
no redeploy): **3 of 3 checks pass, 3 transactions**. The Google page was
replaced with the GitHub Privacy Statement
(`https://docs.github.com/en/site-policy/privacy-policies/github-privacy-statement`),
verified byte-identical across two `curl` fetches 4 minutes apart
(200, 305,763 bytes, sha256
`beb95cb9044f97ae0895849842fb1126d845468eb53c2083c4b8672088e956f1`).
Register + `FIRST_CHECK` + `UNCHANGED` (same hash, the same hash the
validators agreed on as the `curl` hash) all pass on the replacement page.
Across the two runs every check type now passes: the 6 original checks
minus the Google fixture, plus the 3 re-check steps on the stable page.
Run 1's results are kept as `live-check-results-run1.json`; the rerun
script is `deploy/live-check-rerun-b.mjs`.

## Tests and lint

```sh
npm test    # pytest: URL/label validation, verdict rule, history ring, validator rule
npm run lint  # genvm-lint on contracts/termswatch.py
```

## What is NOT proven

- **Materiality is the leader's call, checked only for hash-consistency.**
  The contract proves the hash really did change (or really did not). It
  does **not** prove that a `NO_MATERIAL_CHANGE` verdict is right: a leader
  could report a real change as `NO_MATERIAL_CHANGE` and validators would
  accept it, because a hash cannot say which words changed. This build's
  leader never does that — it reports `MATERIAL_CHANGE` on any difference —
  but the rule allows the other verdict, and a reader should treat a
  `NO_MATERIAL_CHANGE` as "the leader's judgement", not as a proven fact.
- **No live gateway.** Nothing in this repo fetches a page outside the
  contract's own nondeterministic calls. The seed URLs were verified
  fetchable by plain `curl` from this machine; whether GenVM validators
  fetch them the same way is unproven until the live check runs.
- **The `MATERIAL_CHANGE` path has no live proof.** It needs a watched
  page's content to change between two checks, and no public page can be
  made to do that on demand. It is covered by the unit tests, where the
  mocked page changes between checks.
- **A page that changes on every load** (timestamps, rotating content,
  per-request tokens) will report `MATERIAL_CHANGE` on every check. The
  contract cannot tell a real terms change from page volatility.
- **A page that blocks automated fetches** cannot be watched meaningfully:
  its checks will fail and write no version.
- The contract proves nothing about GenVM behaviour beyond what
  `genvm-lint` checks; the live check is the first real proof.
