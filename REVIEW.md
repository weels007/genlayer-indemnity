# What changed

`contracts/Indemnity.py`: `authorize_claim` binds the claim, evidence page,
payout and premium to the insurer's approval, consumed by exactly one
`buy_policy`, so a stranger cannot claim the cap; `expire_policy` with
`POLICY_LIFETIME` (7 days) and `close_cover` let permanently failing evidence
stop blocking the close. Proven by
`tests/direct/test_policies.py::test_an_unauthorized_claim_cannot_drain_the_cover`,
`::test_the_insurer_binds_the_one_claim_a_policy_carries`,
`::test_a_claim_that_never_answers_does_not_block_the_close`,
`::test_a_claim_whose_evidence_never_answers_can_be_expired`, new
`::test_evidence_that_never_answers_cannot_block_the_close`, and live
`tests/integration/test_indemnity.py::test_07_an_unauthorized_claim_cannot_drain_the_cover`
(premium back as credit; Studio 17m10s). Money paths fixed (missing `PAYOUT`
failed 5 tests), green 7m42s, poll credits and re-send only undecided receipts.
Address 0x6Bd7…817b, revision b4a5d5e57066.
