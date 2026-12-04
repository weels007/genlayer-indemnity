# Indemnity

**A cover that pays a claim only when the evidence page proves it.**

<div align="center">

<p>
  <a href="https://github.com/weels007/genlayer-indemnity/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/weels007/genlayer-indemnity/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://github.com/weels007/genlayer-indemnity/actions/workflows/live.yml"><img alt="Live suites" src="https://github.com/weels007/genlayer-indemnity/actions/workflows/live.yml/badge.svg"></a>
  <a href="https://github.com/weels007/genlayer-indemnity/actions/workflows/deploy-contract.yml"><img alt="Deploy contract" src="https://github.com/weels007/genlayer-indemnity/actions/workflows/deploy-contract.yml/badge.svg"></a>
</p>

<p>
  <img alt="GenLayer Studio 61999" src="https://img.shields.io/badge/network-GenLayer%20Studio%2061999-e6c98b">
  <img alt="Python Intelligent Contract" src="https://img.shields.io/badge/contract-Python%20Intelligent%20Contract-957bff">
</p>

</div>

---

An insurer locks a cap. A policyholder pays a premium for one claim, and names the
page that will decide it. When the claim is settled, the committee reads that page
once and answers whether the event it describes actually happened.

A proven claim is paid to its holder out of the cover, and never by more than the
cover still holds: a cap is the whole liability, so a claim larger than what is left
is paid what is left.

Nothing here can prove that an event did *not* happen. So a claim that is not
proven pays nothing and simply books an attempt; after `MAX_ATTEMPTS` of them the
policy lapses, and the insurer may close the cover and take back what is left.

## Why it is a different contract

- **One pool, one cap, many claimants.** The cover is a shared pool with a hard
  ceiling, and every payout is `min(claim, what the pool still holds)`. A second
  proven claim is paid out of what the first left behind, never out of thin air,
  and there is a solvency invariant for the whole register.
- **The premium is income that stays at risk.** It is locked with the cap and paid
  to the insurer when the cover closes, so a cover's economics are visible on
  chain: `cap + premiums − paid` is exactly what goes back.
- **The window is the exit.** A cover takes no new policy after its window, and
  once the window has passed and no claim is waiting, the insurer closes it. A
  claim that is still being settled blocks that one close, and nothing else.
- **Silence is not fraud.** A claim the committee cannot prove costs the holder
  its attempt and nothing else: no bond is slashed, no verdict of fraud is written,
  and the premium already bought the cover it bought.

## Live on GenLayer Studio

`deployment.json` is the single source of truth: the **Deploy Contract** workflow
deploys the register once, writes the file, and commits it back to `main`.

| | |
|---|---|
| **Contract** | [`0x6Bd7eA6F53E9b6470c703bAE4ed792D4f02D817b`](https://explorer-studio.genlayer.com/address/0x6Bd7eA6F53E9b6470c703bAE4ed792D4f02D817b) |
| **Source revision** | `b4a5d5e57066` — the first twelve characters of the SHA-256 of `contracts/Indemnity.py` |
| **Network** | GenLayer Studio — chainId `61999` (`0xf22f`), test GEN only |
| **Evidence** | [Actions](https://github.com/weels007/genlayer-indemnity/actions) — direct, Studio, money paths, every deployment |

The address is checked against this repository: `scripts/verify_deployment.py`
compares the recorded `revision` — the first twelve characters of the SHA-256 of
`contracts/Indemnity.py`, written by the deploy script — with the checkout, and
both live suites refuse to run when the two disagree.

## Lifecycle

```mermaid
flowchart LR
  O["open_cover(terms, window) · cap"] --> C[OPEN<br/>cap locked]
  C -- "buy_policy(claim, evidence) · premium" --> P[PENDING]
  P -- "settle: the page proves the event" --> A[PAID<br/>the holder takes min(claim, left)]
  P -- "settle: the page proves nothing" --> P
  P -- "undecided ×3" --> L[LAPSED<br/>nothing paid]
  C -- "close_cover after the window, no claim waiting" --> X[CLOSED<br/>cap + premiums − paid]
  C -- "cancel_cover, before any policy" --> Y[CANCELLED<br/>the cap back]
```

## How a claim is settled

| Step | What happens |
|---|---|
| **Cover** | A terms page, a cap of `MIN_COVER`…`MAX_COVER`, and a claim window of `MIN_WINDOW`…`MAX_WINDOW` seconds. The cap is locked here. |
| **Policy** | A claim (10–300 chars), one `https` evidence page, the sum insured, and a premium. The premium is locked with the cap. |
| **Read** | `settle_policy` renders the evidence page inside a non-deterministic block, capped at `MAX_PAGE_CHARS`, and the model answers `OCCURRED` or `SILENT` with a verbatim quote. |
| **Ground** | The quote must appear in the page after folding to letters and digits. An answer whose quote cannot be grounded proves nothing. |
| **Consensus** | Validators re-run the fetch and the prompt and must produce the same bit. Disagreement writes nothing. |
| **Pay** | A proved claim is paid `min(sum insured, cap + premiums − paid)` to its holder, and the cover's `paid` grows by exactly that. |
| **Lapse** | An unproved claim books an attempt; after three of them the policy lapses and nothing moves. |

### Error taxonomy

| Tag | Meaning | Consensus behaviour |
|---|---|---|
| `[EXPECTED]` | bad input, wrong caller, a cover or policy in the wrong state | deterministic, must match |
| `[EXTERNAL]` | the evidence page is empty | deterministic, recorded |
| `[TRANSIENT]` | network / 5xx, page unreachable | both transient means agreement, retry |
| `[LLM_ERROR]` | a model response that is not JSON at all | always disagrees → new leader |

A reading the committee cannot parse is **not a proof**: an unreadable or ambiguous
answer, and a quote that cannot be grounded in the page, both prove nothing.
Neither reverts anything, because a revert would roll the attempt back and a claim
nobody can read could never lapse.

## Money rules

Value enters as the insurer's cap and as a premium, and it leaves in exactly three
ways.

- **The insurer binds what a policy may claim.** `authorize_claim` is the insurer's
  alone, only while the cover is open and inside its window, and it binds one claim,
  its evidence page, the payout and the premium. `buy_policy` must present exactly
  such an approval and consumes it, so a stranger can never pick an already-true
  event, pay the minimum premium and claim the whole cap.
- **`open_cover` and `buy_policy` never revert once value is attached.** A refused
  call — a cap or premium out of bounds, a bad terms or evidence URL, a bad window,
  a claim that is too short, a sum insured above the cap, a cover that is closed or
  outside its window, a duplicate reference — becomes a **credit** owned by the
  sender, withdrawable with `withdraw_credit`.
- **A proved claim is paid what the cover still holds**, never more.
- **A claim nobody can answer expires.** A settlement that cannot fetch its page
  reverts, so it books no attempt and never lapses: the claim would sit pending and
  block its cover forever. `expire_policy` is permissionless after
  `POLICY_LIFETIME`, moves no money, and lets the cover close.
- **`close_cover`** returns `cap + premiums − paid` to the insurer, after the window
  and once no claim is still waiting — a pending claim whose own window has passed
  does not block it. **`cancel_cover`** returns the cap before any policy was
  bought.
- **The ledger is updated first and the transfer last**, so a failed transfer rolls
  both back together. Before paying out, the contract checks both the ledger and the
  real balance.

Invariant: `total_in == total_out + locked_total`, credits included.

## Contract API

**Write**

| Method | Who | Purpose |
|---|---|---|
| `open_cover(terms_url, window_seconds, cover_ref)` · payable | anyone | lock a cap behind a claim window |
| `authorize_claim(cover_id, claim, evidence_url, payout, premium)` | the insurer | bind one claim, page, payout and premium |
| `buy_policy(cover_id, claim, evidence_url, payout, policy_ref)` · payable | anyone | pay the approved premium for one approved claim |
| `settle_policy(policy_id)` | anyone | read the page once and pay the claim it proves |
| `expire_policy(policy_id)` | anyone, after `POLICY_LIFETIME` | close a claim whose evidence never answered |
| `close_cover(cover_id)` | the insurer, after the window | take back `cap + premiums − paid` |
| `cancel_cover(cover_id)` | the insurer, before any policy | take the cap back |
| `withdraw_credit()` | anyone with a credit | take back money from a refused call |

**View**

| Method | Returns |
|---|---|
| `get_cover(id)` · `get_covers()` · `get_cover_ids()` | a cover, all covers, the id list |
| `get_policy(id)` · `get_policies(cover_id)` · `get_policy_ids()` | a claim with the quote it was decided on, the claims on one cover, the id list |
| `get_authorization(cover_id)` · `is_policy_expired(id)` | the approvals a cover still holds, whether a claim's window has passed |
| `get_credit(address)` · `get_ledger()` · `get_balance()` | credits, `total_in`, `total_out`, `locked_total`, real balance |
| `get_summary()` · `get_rules()` | counters, and the bounds the contract enforces |

## Security review

| Risk | How Indemnity answers it |
|---|---|
| A claim paid on a misread word | The answer is read as whole words; a negated or ambiguous answer is unread rather than guessed, and a quote that is not in the page proves nothing. |
| Stored text steering a later decision | The compared field is one bit. The quote, the reason and the digest are descriptive and no later call reads them as a decision. |
| A cover paying more than it holds | Every payout is capped by `cap + premiums − paid`, and the ledger is checked against the real balance first. |
| A claim paid twice | A policy is settled once; a settled or lapsed policy refuses any further settlement. |
| A stranger taking the pool | `close_cover` and `cancel_cover` are the insurer's alone, and they always pay the stored insurer. A policy the insurer never authorized is refused as a credit, so a stranger cannot drain a cover. |
| A claim blocking the close forever | A settlement that proves nothing books an attempt, and the third one lapses the policy. A reading that cannot fetch its page reverts and books no attempt at all, so the claim would sit pending forever: `expire_policy` is the clock-bounded exit, and a pending claim whose window has passed no longer blocks `close_cover`. |
| Caller text manipulating the committee | The claim is framed as untrusted data, the page is framed as evidence, and instructions inside either are explicitly ignored. |
| SSRF through the evidence URL | `https` only, no IP literal, no single-label host, no metadata aliases, alphabetic TLD. |
| Replay opening a second cover or policy | References are caller-scoped and recorded once. |
| Unbounded work | 200 covers, 1000 policies, 20 policies per cover, 3 attempts each, capped strings, O(1) summary. |

Residual risks, stated plainly:

- **A cover is a promise, not a reserve.** The cap is what the insurer locked, and
  a claim larger than what is left is paid what is left: a pool that has paid out
  cannot be refilled by a later premium alone.
- **A claim is only as good as its page.** The contract checks that the page shows
  the event, not that the event is the one the holder meant.
- **An insurer may be its own policyholder.** Nothing stops it: the premium and the
  payout then stay inside one account, and the cover ends exactly where it started.
- **Test GEN only.** No mainnet path, no audited token, no upgrade path — by
  design.

## Testing

| Suite | What it covers | Run |
|---|---|---|
| **Direct** | opening, every refusal as a credit, the insurer's approval, the unauthorized claim, the window, the premium, the cap, the lapse, the expiry when every settlement fails, the two exits, the consensus that binds the bit, and the ledger invariant | `pytest tests/direct -v` |
| **Studio** | the deployed register: a page that can prove nothing pays nothing, the attempts that follow, a stranger reaching for the pool, a stranger buying a claim the insurer never bound (no policy, the premium back as a credit), a live claim whose payout is checked twice — the ledger moves and the contract's real balance falls — and a cover closed after its window | `pytest tests/integration -v -s` |
| **End to end** | the money paths without a model: a cap below the floor, the credit taken back, a duplicate reference, a premium below the floor, a claim above the cap, a cover closed before its window, and a cancel that returns the cap | `pytest tests/e2e -v -s` |

Every assertion in the live suites is a delta, and every reference carries the
run's start time, so they can be re-run against the same register.

## Quick start

```bash
pip install -r requirements.txt

genvm-lint check contracts/Indemnity.py   # forbidden imports, storage, nondet misuse
pytest tests/direct -v                    # the whole register, in memory, milliseconds
pytest tests/integration -v -s            # the deployed register, live
pytest tests/e2e -v -s                    # the deployed register's money paths

python scripts/deploy.py                  # deploy once, record deployment.json
python scripts/verify_deployment.py       # the address on file is this source
```

The direct suite mocks the page and the model; the cap, the lapse and every refund
are exercised in memory.

The live suites sign with throwaway Studio accounts that the repository keeps in
Actions secrets — one insurer and one stranger — so no key material is committed.

## Layout

```text
contracts/Indemnity.py          the register
tests/direct/                    covers, policies, consensus, views
tests/integration/               the deployed register, live
tests/e2e/                       the deployed register's money paths
testdata/occurs.txt             a page that proves an event
testdata/ungroundable.txt       a page no quote can be grounded in
scripts/deploy.py               deploys once, records deployment.json
scripts/verify_deployment.py    the address on file is this contract
scripts/wallet.py               keystore from tests/ or a repository secret
deployment.json                 the deployed address (written by the workflow)
.github/workflows/              ci, live, deploy-contract
SUBMISSION.md                   the short pack for a reviewer
```

## Submission

[`SUBMISSION.md`](SUBMISSION.md) is the short pack for a reviewer: what the
contract is, the deployed facts, what each suite proves, and the limits that are
still true.

`python scripts/verify_deployment.py` proves the address and the source are the
same thing, which is the one claim a reviewer cannot check from the contract
alone.

## License

[MIT](LICENSE).
