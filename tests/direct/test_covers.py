"""A cover: the cap it locks, the window it runs for, and the exits.

A cover starts with one terms page, one cap and one claim window. Every refusal
on a payable call is a credit, never a revert, because the money was already
attached when the call arrived.
"""

import json

import pytest

TERMS = "https://terms.example.com/indemnity"
UNGROUNDABLE = "https://evidence.example.com/ungroundable"
COVER = 1000
WINDOW = 3600
CLAIM = "The event named in the claim happened."
OCCURS = "https://evidence.example.com/occurs"
PAYOUT = 400
PREMIUM = 50


def _deployed(direct_deploy):
    return direct_deploy("contracts/Indemnity.py")


def _opened(
    direct_vm,
    contract,
    insurer,
    ref="ref-1",
    value=COVER,
    url=TERMS,
    window=WINDOW,
    authorize=OCCURS,
):
    direct_vm.sender = insurer
    direct_vm.value = value
    result = contract.open_cover(url, window, ref)
    direct_vm.value = 0
    if isinstance(result, str) and result.startswith("in-") and authorize:
        contract.authorize_claim(result, CLAIM, authorize, PAYOUT, PREMIUM)
    return result


def _policied(direct_vm, contract, holder, cover_id, payout=PAYOUT, premium=PREMIUM, url=None):
    direct_vm.sender = holder
    direct_vm.value = premium
    policy_id = contract.buy_policy(
        cover_id,
        CLAIM,
        url or OCCURS,
        payout,
        "policy-ref-1",
    )
    direct_vm.value = 0
    return policy_id


def test_a_cover_locks_its_cap(direct_vm, direct_deploy, direct_alice):
    direct_vm.warp("2025-01-01T00:00:00Z")
    contract = _deployed(direct_deploy)

    cover_id = _opened(direct_vm, contract, direct_alice)

    assert cover_id == "in-1"

    record = contract.get_cover(cover_id)
    assert record["status"] == "OPEN"
    assert record["cap"] == COVER
    assert record["premiums"] == 0
    assert record["paid"] == 0
    assert record["remaining"] == COVER
    assert record["policy_count"] == 0
    assert record["terms_url"] == TERMS
    assert record["closes_ts"] == record["created_ts"] + WINDOW

    assert contract.get_ledger() == {
        "total_in": COVER,
        "total_out": 0,
        "locked_total": COVER,
    }
    assert contract.get_summary()["covers"] == 1


def test_a_zero_cap_is_a_plain_revert(direct_vm, direct_deploy, direct_alice):
    contract = _deployed(direct_deploy)

    direct_vm.sender = direct_alice
    direct_vm.value = 0
    with direct_vm.expect_revert("[EXPECTED]:zero_cap"):
        contract.open_cover(TERMS, WINDOW, "ref-1")

    assert contract.get_cover_ids()["ids"] == []


def test_a_refused_cover_becomes_a_credit(direct_vm, direct_deploy, direct_alice):
    contract = _deployed(direct_deploy)

    assert _opened(direct_vm, contract, direct_alice, value=499) == "credit"
    assert _opened(direct_vm, contract, direct_alice, value=50001) == "credit"
    assert (
        _opened(
            direct_vm, contract, direct_alice, url="http://terms.example.com/x"
        )
        == "credit"
    )
    assert _opened(direct_vm, contract, direct_alice, window=30) == "credit"
    assert _opened(direct_vm, contract, direct_alice, ref="") == "credit"

    assert _opened(direct_vm, contract, direct_alice, ref="same") == "in-1"
    assert _opened(direct_vm, contract, direct_alice, ref="same") == "credit"

    # Below the floor, above the cap, and four refusals of a whole cap: every
    # one of them is money the sender still owns.
    expected = 499 + 50001 + 4 * COVER
    assert contract.get_credit(direct_alice) == expected

    ledger = contract.get_ledger()
    assert ledger["total_in"] == expected + COVER
    assert ledger["locked_total"] == ledger["total_in"]
    assert ledger["total_out"] == 0

    direct_vm.sender = direct_alice
    contract.withdraw_credit()

    ledger = contract.get_ledger()
    assert contract.get_credit(direct_alice) == 0
    assert ledger["total_out"] == expected
    assert ledger["total_in"] == ledger["total_out"] + ledger["locked_total"]


def test_the_insurer_cancels_a_cover_with_no_policy(
    direct_vm, direct_deploy, direct_alice
):
    contract = _deployed(direct_deploy)
    cover_id = _opened(direct_vm, contract, direct_alice)

    direct_vm.sender = direct_alice
    contract.cancel_cover(cover_id)

    record = contract.get_cover(cover_id)
    assert record["status"] == "CANCELLED"
    assert contract.get_summary()["cancelled"] == 1

    ledger = contract.get_ledger()
    assert ledger["total_out"] == COVER
    assert ledger["locked_total"] == 0

    with direct_vm.expect_revert("[EXPECTED]:cover_closed"):
        contract.cancel_cover(cover_id)


def test_a_cover_with_a_policy_is_not_cancelled(
    direct_vm, direct_deploy, direct_alice, direct_bob
):
    contract = _deployed(direct_deploy)
    cover_id = _opened(direct_vm, contract, direct_alice)
    _policied(direct_vm, contract, direct_bob, cover_id)

    direct_vm.sender = direct_alice
    with direct_vm.expect_revert("[EXPECTED]:cover_has_policies"):
        contract.cancel_cover(cover_id)

    assert contract.get_cover(cover_id)["status"] == "OPEN"


def test_only_the_insurer_closes_or_cancels(
    direct_vm, direct_deploy, direct_alice, direct_owner
):
    contract = _deployed(direct_deploy)
    cover_id = _opened(direct_vm, contract, direct_alice)

    direct_vm.sender = direct_owner
    with direct_vm.expect_revert("[EXPECTED]:not_insurer"):
        contract.cancel_cover(cover_id)
    with direct_vm.expect_revert("[EXPECTED]:not_insurer"):
        contract.close_cover(cover_id)

    assert contract.get_cover(cover_id)["status"] == "OPEN"


def test_a_cover_is_not_closed_before_its_window(
    direct_vm, direct_deploy, direct_alice
):
    direct_vm.warp("2025-01-01T00:00:00Z")
    contract = _deployed(direct_deploy)
    cover_id = _opened(direct_vm, contract, direct_alice)

    direct_vm.warp("2025-01-01T00:30:00Z")
    direct_vm.sender = direct_alice
    with direct_vm.expect_revert("[EXPECTED]:cover_not_expired"):
        contract.close_cover(cover_id)

    assert contract.get_cover(cover_id)["status"] == "OPEN"


def test_a_cover_waits_for_a_pending_policy(
    direct_vm, direct_deploy, direct_alice, direct_bob
):
    direct_vm.warp("2025-01-01T00:00:00Z")
    contract = _deployed(direct_deploy)
    cover_id = _opened(direct_vm, contract, direct_alice)
    _policied(direct_vm, contract, direct_bob, cover_id)

    direct_vm.warp("2025-01-01T02:00:00Z")
    direct_vm.sender = direct_alice
    with direct_vm.expect_revert("[EXPECTED]:policy_pending"):
        contract.close_cover(cover_id)


def test_the_cover_closes_and_the_pool_comes_back(
    direct_vm, direct_deploy, direct_alice, direct_bob, direct_owner
):
    direct_vm.warp("2025-01-01T00:00:00Z")
    contract = _deployed(direct_deploy)
    cover_id = _opened(direct_vm, contract, direct_alice, authorize=UNGROUNDABLE)
    policy_id = _policied(
        direct_vm, contract, direct_bob, cover_id, url=UNGROUNDABLE
    )

    # A page whose whole text is too short to quote cannot prove anything, so
    # three settlements lapse the policy and nothing is paid out.
    direct_vm.mock_web(
        r".*evidence\.example\.com/ungroundable.*", {"status": 200, "body": "ok."}
    )
    direct_vm.mock_llm(
        r"(?s).*\[\[INDEMNITY_READING\]\].*evidence\.example\.com/ungroundable.*",
        json.dumps({"answer": "SILENT", "quote": "", "reason": "it does not say"}),
    )
    direct_vm.sender = direct_owner
    for _ in range(3):
        contract.settle_policy(policy_id)

    assert contract.get_policy(policy_id)["status"] == "LAPSED"

    direct_vm.warp("2025-01-01T02:00:00Z")
    direct_vm.sender = direct_alice
    contract.close_cover(cover_id)

    record = contract.get_cover(cover_id)
    assert record["status"] == "CLOSED"
    assert record["premiums"] == 50
    assert record["paid"] == 0
    assert contract.get_summary()["closed"] == 1

    ledger = contract.get_ledger()
    # The insurer takes the cap and the premium of a claim nobody proved.
    assert ledger["total_out"] == COVER + 50
    assert ledger["locked_total"] == 0
    assert ledger["total_in"] == ledger["total_out"] + ledger["locked_total"]


def test_a_closed_cover_is_final(direct_vm, direct_deploy, direct_alice):
    direct_vm.warp("2025-01-01T00:00:00Z")
    contract = _deployed(direct_deploy)
    cover_id = _opened(direct_vm, contract, direct_alice)

    direct_vm.sender = direct_alice
    contract.cancel_cover(cover_id)

    with direct_vm.expect_revert("[EXPECTED]:cover_closed"):
        contract.close_cover(cover_id)

    with pytest.raises(Exception):
        contract.get_policy("ip-404")
