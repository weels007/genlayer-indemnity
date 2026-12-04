"""A policy: one claim, one evidence page, and a payout capped by the cover.

Nothing can prove that an event did not happen, so an unproven claim pays nothing
and books an attempt. After three attempts the policy lapses and the insurer may
close the cover.
"""

import json

import pytest

TERMS = "https://terms.example.com/indemnity"
OCCURS = "https://evidence.example.com/occurs"
UNGROUNDABLE = "https://evidence.example.com/ungroundable"

CLAIM = "The project shipped version 1.0 of its software."
OCCURS_PAGE = (
    "The project shipped version 1.0 of its software on the first of March. The "
    "release notes are published, and the changelog lists every fix."
)
OCCURS_QUOTE = "The project shipped version 1.0 of its software on the first of March."

COVER = 1000
PREMIUM = 50
PAYOUT = 400
ATTEMPTS = 3


def _deployed(direct_deploy):
    return direct_deploy("contracts/Indemnity.py")


def _mock_pages(direct_vm):
    direct_vm.mock_web(r".*evidence\.example\.com/occurs.*", {"status": 200, "body": OCCURS_PAGE})
    direct_vm.mock_web(
        r".*evidence\.example\.com/ungroundable.*", {"status": 200, "body": "ok."}
    )


def _mock_answer(direct_vm, fragment, answer, quote):
    direct_vm.mock_llm(
        r"(?s).*\[\[INDEMNITY_READING\]\].*" + fragment + r".*",
        json.dumps({"answer": answer, "quote": quote, "reason": "the page says so"}),
    )


def _cover(direct_vm, contract, insurer, value=COVER, window=3600, authorize=OCCURS):
    direct_vm.sender = insurer
    direct_vm.value = value
    cover_id = contract.open_cover(TERMS, window, "cover-ref-1")
    direct_vm.value = 0
    if authorize:
        contract.authorize_claim(cover_id, CLAIM, authorize, PAYOUT, PREMIUM)
    return cover_id


def _policy(
    direct_vm,
    contract,
    holder,
    cover_id,
    payout=PAYOUT,
    premium=PREMIUM,
    url=OCCURS,
    ref="policy-ref-1",
):
    direct_vm.sender = holder
    direct_vm.value = premium
    policy_id = contract.buy_policy(cover_id, CLAIM, url, payout, ref)
    direct_vm.value = 0
    return policy_id


def test_a_policy_locks_the_premium(
    direct_vm, direct_deploy, direct_alice, direct_bob
):
    direct_vm.warp("2025-01-01T00:00:00Z")
    contract = _deployed(direct_deploy)
    cover_id = _cover(direct_vm, contract, direct_alice)

    policy_id = _policy(direct_vm, contract, direct_bob, cover_id)
    assert policy_id == "ip-1"

    policy = contract.get_policy(policy_id)
    assert policy["status"] == "PENDING"
    assert policy["cover_id"] == cover_id
    assert policy["claim"] == CLAIM
    assert policy["evidence_url"] == OCCURS
    assert policy["payout"] == PAYOUT
    assert policy["premium"] == PREMIUM
    assert policy["paid"] == 0
    assert policy["attempts"] == 0

    cover = contract.get_cover(cover_id)
    assert cover["premiums"] == PREMIUM
    assert cover["policy_count"] == 1
    assert cover["remaining"] == COVER + PREMIUM

    ledger = contract.get_ledger()
    assert ledger["total_in"] == COVER + PREMIUM
    assert ledger["locked_total"] == COVER + PREMIUM


def test_a_zero_premium_is_a_plain_revert(
    direct_vm, direct_deploy, direct_alice, direct_bob
):
    contract = _deployed(direct_deploy)
    cover_id = _cover(direct_vm, contract, direct_alice)

    direct_vm.sender = direct_bob
    direct_vm.value = 0
    with direct_vm.expect_revert("[EXPECTED]:zero_premium"):
        contract.buy_policy(cover_id, CLAIM, OCCURS, PAYOUT, "policy-ref-zero")

    assert contract.get_policy_ids()["ids"] == []


def test_a_refused_policy_becomes_a_credit(
    direct_vm, direct_deploy, direct_alice, direct_bob
):
    contract = _deployed(direct_deploy)
    cover_id = _cover(direct_vm, contract, direct_alice)

    assert _policy(direct_vm, contract, direct_bob, "in-404", ref="r-unknown") == "credit"
    assert (
        _policy(direct_vm, contract, direct_bob, cover_id, premium=9, ref="r-small")
        == "credit"
    )
    assert (
        _policy(direct_vm, contract, direct_bob, cover_id, premium=2001, ref="r-large")
        == "credit"
    )
    assert (
        _policy(direct_vm, contract, direct_bob, cover_id, payout=0, ref="r-zero")
        == "credit"
    )
    assert (
        _policy(direct_vm, contract, direct_bob, cover_id, payout=COVER + 1, ref="r-over")
        == "credit"
    )
    assert (
        _policy(
            direct_vm,
            contract,
            direct_bob,
            cover_id,
            url="http://evidence.example.com/occurs",
            ref="r-http",
        )
        == "credit"
    )

    assert _policy(direct_vm, contract, direct_bob, cover_id, ref="r-same") == "ip-1"
    assert (
        _policy(direct_vm, contract, direct_bob, cover_id, ref="r-same") == "credit"
    )

    expected = 9 + 2001 + PREMIUM * 5
    assert contract.get_credit(direct_bob) == expected

    direct_vm.sender = direct_bob
    contract.withdraw_credit()
    assert contract.get_credit(direct_bob) == 0
    assert contract.get_ledger()["total_in"] == (
        contract.get_ledger()["total_out"] + contract.get_ledger()["locked_total"]
    )


def test_a_policy_outside_the_window_is_a_credit(
    direct_vm, direct_deploy, direct_alice, direct_bob
):
    direct_vm.warp("2025-01-01T00:00:00Z")
    contract = _deployed(direct_deploy)
    cover_id = _cover(direct_vm, contract, direct_alice)

    direct_vm.warp("2025-01-01T02:00:00Z")
    assert _policy(direct_vm, contract, direct_bob, cover_id, ref="r-late") == "credit"

    assert contract.get_policy_ids()["ids"] == []
    assert contract.get_credit(direct_bob) == PREMIUM


def test_a_policy_on_a_cancelled_cover_is_a_credit(
    direct_vm, direct_deploy, direct_alice, direct_bob
):
    contract = _deployed(direct_deploy)
    cover_id = _cover(direct_vm, contract, direct_alice)

    direct_vm.sender = direct_alice
    contract.cancel_cover(cover_id)

    assert _policy(direct_vm, contract, direct_bob, cover_id, ref="r-closed") == "credit"
    assert contract.get_credit(direct_bob) == PREMIUM


def test_a_proven_claim_pays_the_holder(
    direct_vm, direct_deploy, direct_alice, direct_bob, direct_owner
):
    direct_vm.warp("2025-01-01T00:00:00Z")
    contract = _deployed(direct_deploy)
    cover_id = _cover(direct_vm, contract, direct_alice)
    policy_id = _policy(direct_vm, contract, direct_bob, cover_id)

    _mock_pages(direct_vm)
    _mock_answer(direct_vm, r"evidence\.example\.com/occurs", "OCCURRED", OCCURS_QUOTE)

    direct_vm.sender = direct_owner
    assert contract.settle_policy(policy_id) == "paid"

    policy = contract.get_policy(policy_id)
    assert policy["status"] == "PAID"
    assert policy["paid"] == PAYOUT
    assert policy["attempts"] == 1
    assert policy["quote"] == OCCURS_QUOTE
    assert len(policy["digest"]) == 64

    cover = contract.get_cover(cover_id)
    assert cover["paid"] == PAYOUT
    assert cover["remaining"] == COVER + PREMIUM - PAYOUT

    ledger = contract.get_ledger()
    assert ledger["total_out"] == PAYOUT
    assert ledger["total_in"] == ledger["total_out"] + ledger["locked_total"]
    assert contract.get_summary()["paid"] == 1


def test_the_payout_is_capped_by_the_cover(
    direct_vm, direct_deploy, direct_alice, direct_bob, direct_owner
):
    direct_vm.warp("2025-01-01T00:00:00Z")
    contract = _deployed(direct_deploy)
    cover_id = _cover(direct_vm, contract, direct_alice, authorize=None)
    direct_vm.sender = direct_alice
    contract.authorize_claim(cover_id, CLAIM, OCCURS, COVER, 10)
    contract.authorize_claim(cover_id, CLAIM, OCCURS, 500, 10)

    first = _policy(
        direct_vm,
        contract,
        direct_bob,
        cover_id,
        payout=COVER,
        premium=10,
        ref="policy-a",
    )
    second = _policy(
        direct_vm,
        contract,
        direct_owner,
        cover_id,
        payout=500,
        premium=10,
        ref="policy-b",
    )

    _mock_pages(direct_vm)
    _mock_answer(direct_vm, r"evidence\.example\.com/occurs", "OCCURRED", OCCURS_QUOTE)

    direct_vm.sender = direct_bob
    assert contract.settle_policy(first) == "paid"
    assert contract.get_policy(first)["paid"] == COVER
    assert contract.get_cover(cover_id)["remaining"] == COVER + 20 - COVER

    # The second claim is proved as well, and the cover can only pay what it
    # still holds: a cap is the whole liability.
    direct_vm.sender = direct_owner
    assert contract.settle_policy(second) == "paid"

    policy = contract.get_policy(second)
    assert policy["status"] == "PAID"
    assert policy["paid"] == 20
    assert contract.get_policy(second)["payout"] == 500
    assert contract.get_cover(cover_id)["remaining"] == 0
    assert contract.get_ledger()["total_out"] == COVER + 20


def test_an_unproven_claim_lapses_after_three_attempts(
    direct_vm, direct_deploy, direct_alice, direct_bob, direct_owner
):
    direct_vm.warp("2025-01-01T00:00:00Z")
    contract = _deployed(direct_deploy)
    cover_id = _cover(direct_vm, contract, direct_alice, authorize=UNGROUNDABLE)
    policy_id = _policy(
        direct_vm, contract, direct_bob, cover_id, url=UNGROUNDABLE, ref="policy-lapse"
    )

    _mock_pages(direct_vm)
    _mock_answer(direct_vm, r"evidence\.example\.com/ungroundable", "SILENT", "")

    direct_vm.sender = direct_owner
    for attempt in range(1, ATTEMPTS + 1):
        assert contract.settle_policy(policy_id) == ""
        assert contract.get_policy(policy_id)["attempts"] == attempt

    assert contract.get_policy(policy_id)["status"] == "LAPSED"
    assert contract.get_summary()["lapsed"] == 1

    ledger = contract.get_ledger()
    assert ledger["total_out"] == 0
    assert ledger["locked_total"] == COVER + PREMIUM

    with direct_vm.expect_revert("[EXPECTED]:policy_not_pending"):
        contract.settle_policy(policy_id)


def test_an_ungrounded_quote_pays_nothing(
    direct_vm, direct_deploy, direct_alice, direct_bob, direct_owner
):
    direct_vm.warp("2025-01-01T00:00:00Z")
    contract = _deployed(direct_deploy)
    cover_id = _cover(direct_vm, contract, direct_alice, authorize=UNGROUNDABLE)
    policy_id = _policy(
        direct_vm, contract, direct_bob, cover_id, url=UNGROUNDABLE, ref="policy-unread"
    )

    _mock_pages(direct_vm)
    _mock_answer(
        direct_vm,
        r"evidence\.example\.com/ungroundable",
        "OCCURRED",
        "the sentence the page does not contain at all",
    )

    direct_vm.sender = direct_owner
    assert contract.settle_policy(policy_id) == ""

    policy = contract.get_policy(policy_id)
    assert policy["status"] == "PENDING"
    assert policy["attempts"] == 1
    assert policy["paid"] == 0
    assert policy["quote"] == ""
    assert contract.get_ledger()["total_out"] == 0


def test_an_unreadable_answer_books_an_attempt(
    direct_vm, direct_deploy, direct_alice, direct_bob, direct_owner
):
    direct_vm.warp("2025-01-01T00:00:00Z")
    contract = _deployed(direct_deploy)
    cover_id = _cover(direct_vm, contract, direct_alice)
    policy_id = _policy(direct_vm, contract, direct_bob, cover_id, ref="policy-unread2")

    _mock_pages(direct_vm)
    _mock_answer(direct_vm, r"evidence\.example\.com/occurs", "UNDECIDED", "")

    direct_vm.sender = direct_owner
    assert contract.settle_policy(policy_id) == ""

    direct_vm.clear_mocks()
    _mock_pages(direct_vm)
    _mock_answer(direct_vm, r"evidence\.example\.com/occurs", "NOT OCCURRED", OCCURS_QUOTE)
    assert contract.settle_policy(policy_id) == ""

    assert contract.get_policy(policy_id)["attempts"] == 2
    assert contract.get_policy(policy_id)["paid"] == 0


def test_the_reading_reports_the_quote_and_the_digest(
    direct_vm, direct_deploy, direct_alice, direct_bob, direct_owner
):
    direct_vm.warp("2025-01-01T00:00:00Z")
    contract = _deployed(direct_deploy)
    cover_id = _cover(direct_vm, contract, direct_alice)
    policy_id = _policy(direct_vm, contract, direct_bob, cover_id, ref="policy-reading")

    _mock_pages(direct_vm)
    _mock_answer(direct_vm, r"evidence\.example\.com/occurs", "OCCURRED", OCCURS_QUOTE)

    direct_vm.sender = direct_owner
    contract.settle_policy(policy_id)

    policies = contract.get_policies(cover_id)["policies"]
    assert len(policies) == 1
    assert policies[0]["policy_id"] == policy_id
    assert policies[0]["quote"] == OCCURS_QUOTE
    assert len(policies[0]["digest"]) == 64
    assert policies[0]["reason"] == "the page says so"

    with pytest.raises(Exception):
        contract.get_policy("ip-404")



def test_an_unauthorized_claim_cannot_drain_the_cover(
    direct_vm, direct_deploy, direct_alice, direct_bob
):
    """A stranger cannot pick an already-true page and claim the whole cap."""
    direct_vm.warp("2025-01-01T00:00:00Z")
    contract = _deployed(direct_deploy)
    cover_id = _cover(direct_vm, contract, direct_alice, authorize=None)

    credit_before = contract.get_credit(direct_bob)
    assert (
        _policy(direct_vm, contract, direct_bob, cover_id, ref="r-unapproved")
        == "credit"
    )
    assert contract.get_credit(direct_bob) == credit_before + PREMIUM
    assert contract.get_policy_ids()["ids"] == []
    assert contract.get_cover(cover_id)["policy_count"] == 0
    assert contract.get_ledger()["total_out"] == 0


def test_the_insurer_binds_the_one_claim_a_policy_carries(
    direct_vm, direct_deploy, direct_alice, direct_bob
):
    direct_vm.warp("2025-01-01T00:00:00Z")
    contract = _deployed(direct_deploy)
    cover_id = _cover(direct_vm, contract, direct_alice, authorize=None)

    direct_vm.sender = direct_alice
    contract.authorize_claim(cover_id, CLAIM, OCCURS, PAYOUT, PREMIUM)
    assert contract.get_authorization(cover_id)["count"] == 1

    policy_id = _policy(direct_vm, contract, direct_bob, cover_id, ref="r-approved")
    assert policy_id == "ip-1"
    assert contract.get_authorization(cover_id)["count"] == 0

    # The approval is consumed with the policy: one approval, one policy.
    assert _policy(direct_vm, contract, direct_bob, cover_id, ref="r-again") == "credit"


def test_a_claim_that_never_answers_does_not_block_the_close(
    direct_vm, direct_deploy, direct_alice, direct_bob
):
    """A reading that cannot fetch its page books no attempt, so the claim stays
    pending forever: the cover must still close once the claim's window is out."""
    direct_vm.warp("2025-01-01T00:00:00Z")
    contract = _deployed(direct_deploy)
    cover_id = _cover(
        direct_vm, contract, direct_alice, window=60, authorize=UNGROUNDABLE
    )
    _policy(
        direct_vm,
        contract,
        direct_bob,
        cover_id,
        url=UNGROUNDABLE,
        ref="p-stall",
    )

    direct_vm.warp("2025-01-01T00:02:00Z")
    direct_vm.sender = direct_alice
    with direct_vm.expect_revert("[EXPECTED]:policy_pending"):
        contract.close_cover(cover_id)

    # The evidence never answers, so no second attempt is ever booked.
    direct_vm.warp("2025-01-09T00:00:00Z")
    direct_vm.sender = direct_alice
    contract.close_cover(cover_id)

    record = contract.get_cover(cover_id)
    assert record["status"] == "CLOSED"
    ledger = contract.get_ledger()
    assert ledger["total_out"] == COVER + PREMIUM
    assert ledger["locked_total"] == 0
    assert ledger["total_in"] == ledger["total_out"] + ledger["locked_total"]


def test_a_claim_whose_evidence_never_answers_can_be_expired(
    direct_vm, direct_deploy, direct_alice, direct_bob
):
    direct_vm.warp("2025-01-01T00:00:00Z")
    contract = _deployed(direct_deploy)
    cover_id = _cover(direct_vm, contract, direct_alice, authorize=UNGROUNDABLE)
    policy_id = _policy(
        direct_vm, contract, direct_bob, cover_id, url=UNGROUNDABLE, ref="p-expire"
    )

    direct_vm.warp("2025-01-05T00:00:00Z")
    with direct_vm.expect_revert("[EXPECTED]:not_expired"):
        contract.expire_policy(policy_id)

    direct_vm.warp("2025-01-09T00:00:00Z")
    contract.expire_policy(policy_id)

    policy = contract.get_policy(policy_id)
    assert policy["status"] == "EXPIRED"
    assert contract.is_policy_expired(policy_id) is True
    assert contract.get_summary()["expired"] == 1
    assert contract.get_ledger()["locked_total"] == COVER + PREMIUM

    with direct_vm.expect_revert("[EXPECTED]:policy_not_pending"):
        contract.settle_policy(policy_id)


def test_evidence_that_never_answers_cannot_block_the_close(
    direct_vm, direct_deploy, direct_alice, direct_bob
):
    """A settlement that cannot fetch its page reverts, so it books no attempt and
    the claim never lapses: the cover would stay open forever without the clock.

    `expire_policy` moves no money, and only then does the close go through.
    """
    direct_vm.warp("2025-01-01T00:00:00Z")
    contract = _deployed(direct_deploy)
    cover_id = _cover(direct_vm, contract, direct_alice)
    policy_id = _policy(direct_vm, contract, direct_bob, cover_id, ref="p-never")

    direct_vm.mock_web(r".*evidence\.example\.com.*", {"status": 200, "body": ""})
    _mock_answer(direct_vm, r"evidence\.example\.com/occurs", "OCCURRED", OCCURS_QUOTE)

    for _ in range(3):
        with direct_vm.expect_revert("[EXTERNAL]:empty_page"):
            contract.settle_policy(policy_id)

    policy = contract.get_policy(policy_id)
    assert policy["status"] == "PENDING"
    assert policy["attempts"] == 0, "a reading that failed must book no attempt"

    # The claim is still waiting, so the cover cannot be closed on the window.
    direct_vm.sender = direct_alice
    direct_vm.warp("2025-01-01T01:00:01Z")
    with direct_vm.expect_revert("[EXPECTED]:policy_pending"):
        contract.close_cover(cover_id)

    direct_vm.warp("2025-01-09T00:00:00Z")
    contract.expire_policy(policy_id)
    assert contract.get_policy(policy_id)["status"] == "EXPIRED"
    assert contract.is_policy_expired(policy_id) is True

    contract.close_cover(cover_id)

    record = contract.get_cover(cover_id)
    assert record["status"] == "CLOSED"

    ledger = contract.get_ledger()
    assert ledger["total_out"] == COVER + PREMIUM
    assert ledger["locked_total"] == 0
    assert ledger["total_in"] == ledger["total_out"] + ledger["locked_total"]
