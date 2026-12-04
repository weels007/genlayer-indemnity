# Indemnity — submission pack

**A cover that pays a claim only when the evidence page proves it.**

## The idea

An insurer locks a cap. A policyholder pays a premium for one claim and names the
page that will decide it. Settling the claim reads that page once and answers
whether the event it describes actually happened.

The insurer, and only the insurer, binds that claim first: `authorize_claim`
records one claim, its evidence page, the payout and the premium, and `buy_policy`
must present exactly that approval and consumes it. A stranger can never pick an
already-true event, pay the minimum premium and claim the whole cap.

A proven claim is paid to its holder out of the cover, and never by more than the
cover still holds: `cap + premiums − paid` is the whole liability. A claim that is
not proven pays nothing and books an attempt; after three attempts the policy
lapses, and the insurer may close the cover and take back what is left.

A reading that cannot fetch its page reverts and books no attempt at all, so such a
claim would sit pending forever: `expire_policy` is permissionless after
`POLICY_LIFETIME`, moves no money, and a pending claim whose own window has
passed no longer blocks the cover's close.

The quote and the digest of what was read are stored so a reader can check the
decision, and no later call reads them as a decision.

## Deployed facts

| | |
|---|---|
| Network | GenLayer Studio — chainId `61999` (`0xf22f`) |
| Contract | [`0x6Bd7eA6F53E9b6470c703bAE4ed792D4f02D817b`](https://explorer-studio.genlayer.com/address/0x6Bd7eA6F53E9b6470c703bAE4ed792D4f02D817b) |
| Source revision | `b4a5d5e57066` — the first twelve characters of the SHA-256 of `contracts/Indemnity.py` |
| Owner | none: no pause, no setter, no upgrade path |
| Money | test GEN only |

`deployment.json` records the same address and revision: the Deploy Contract
workflow writes both together, and a fresh deployment replaces them together.
`python scripts/verify_deployment.py` recomputes that revision from the checkout
and fails if the contract has drifted from the recorded address.

## What is proven, and where

| Suite | Proves |
|---|---|
| **Direct**, in memory | opening, every refusal as a credit, the insurer's approval and the unauthorized claim, the window, the premium, the payout capped by the pool, the lapse after three attempts, the expiry that does not block the close, both exits, the validator's agreement on the bit, and the ledger invariant |
| **Studio**, live | a claim nobody could prove is settled three times and lapses without moving money, a stranger cannot close or cancel a cover, a stranger cannot buy a claim the insurer never bound — no policy is written and the premium is left as a credit — a live claim whose payout is checked twice — the ledger moves and the contract's real balance falls — and a cover closed after its window with the whole cap returned |
| **Money paths**, live | a cap below the floor as a credit and the credit withdrawn, a duplicate reference, a premium below the floor, a claim above the cap, a cover closed before its window, and a cancel that returns the whole cap |
| **Lint** | `genvm-lint check contracts/Indemnity.py` |

Every public method — eight writes and thirteen views — is exercised against the
deployed address. The evidence is the
[Actions](https://github.com/weels007/genlayer-indemnity/actions) history.

The live suites sign with throwaway Studio accounts that live in Actions secrets —
one insurer and one stranger — so no key material is committed.

## The review, point by point

| Asked for | Where it is proven |
|---|---|
| A claim, its evidence page, its payout and its premium bound to the insurer's approval, so a stranger cannot pay the minimum premium and claim the whole cap | `tests/direct/test_policies.py::test_an_unauthorized_claim_cannot_drain_the_cover` (in memory) and `tests/integration/test_indemnity.py::test_07_an_unauthorized_claim_cannot_drain_the_cover` on the deployed cover — the insurer opens without approving, the stranger buys, no policy is written, the premium comes back as a credit, and the cap is untouched |
| One approval backs one policy and is consumed with it | `tests/direct/test_policies.py::test_the_insurer_binds_the_one_claim_a_policy_carries` — a second buy with the same approval is a credit |
| A bounded exit when the evidence stays unreachable or empty, so a pending claim cannot lock the cover forever | `tests/direct/test_policies.py::test_a_claim_that_never_answers_does_not_block_the_close` and `::test_evidence_that_never_answers_cannot_block_the_close` — three failing settlements revert and book no attempt, the close is refused as `policy_pending`, `expire_policy` moves no money after `POLICY_LIFETIME`, and the close then returns `cap + premiums − paid`; `::test_a_claim_whose_evidence_never_answers_can_be_expired` pins the expiry itself |

The expiry runs in memory because `POLICY_LIFETIME` is seven days of chain time,
and because a live run cannot be made to fail every settlement on demand. The
deployed register proves the neighbouring paths: the attempts that lapse a claim,
the close after the window with the whole cap returned, and the refusals.

## Limits, stated plainly

- **A cover is a promise, not a reserve.** The cap is what the insurer locked, and
  a claim larger than what is left is paid what is left. A pool that has paid out
  cannot be refilled by a later premium alone.
- **A claim is only as good as its page and its approval.** The contract checks
  that the page shows the event and that the insurer bound exactly that claim, not
  that the event is the one the holder meant, and it cannot prove that anything did
  not happen — an unproven claim is not a finding of fraud.
- **A claim nobody answers is bounded by the clock.** `expire_policy` closes it
  after `POLICY_LIFETIME`, moves no money, and lets the cover close. Without it, a
  page that never answers would book no attempt and hold the pool forever.
- **An insurer may be its own policyholder.** Nothing stops it: the premium and the
  payout then stay inside one account, and the cover ends exactly where it started.
- **A transaction is retried with a larger fee deposit.** Studio has been reverting
  sends that carry only the fee its client quotes, at the EVM step and before any
  contract code runs. The deploy script and both live suites retry with more. A
  reverted send never landed, so the retry is the same call rather than a second
  one.
- **Studio only.** No mainnet, no audited token, no upgrade path — by design.

## Try it

```bash
pip install -r requirements.txt

python scripts/verify_deployment.py     # the address is this source
pytest tests/direct -v                  # the whole register, in memory, milliseconds
pytest tests/integration -v -s          # the deployed register, live
pytest tests/e2e -v -s                  # the deployed register's money paths
```
