"""Views: what the register admits about itself, and what a reader can check."""

import json

TERMS = "https://terms.example.com/indemnity"
OCCURS = "https://evidence.example.com/occurs"

CLAIM = "The project shipped version 1.0 of its software."
OCCURS_PAGE = (
    "The project shipped version 1.0 of its software on the first of March. The "
    "release notes are published, and the changelog lists every fix."
)
OCCURS_QUOTE = "The project shipped version 1.0 of its software on the first of March."

COVER = 1000
PREMIUM = 50


def _deployed(direct_deploy):
    return direct_deploy("contracts/Indemnity.py")


def _cover(direct_vm, contract, insurer, ref="cover-ref-1", value=COVER):
    direct_vm.sender = insurer
    direct_vm.value = value
    cover_id = contract.open_cover(TERMS, 3600, ref)
    direct_vm.value = 0
    contract.authorize_claim(cover_id, CLAIM, OCCURS, 400, 50)
    return cover_id


def _policy(direct_vm, contract, holder, cover_id, ref="policy-ref-1"):
    direct_vm.sender = holder
    direct_vm.value = PREMIUM
    policy_id = contract.buy_policy(cover_id, CLAIM, OCCURS, 400, ref)
    direct_vm.value = 0
    return policy_id


def _mock_reading(direct_vm):
    direct_vm.mock_web(
        r".*evidence\.example\.com/occurs.*", {"status": 200, "body": OCCURS_PAGE}
    )
    direct_vm.mock_llm(
        r"(?s).*\[\[INDEMNITY_READING\]\].*evidence\.example\.com/occurs.*",
        json.dumps(
            {"answer": "OCCURRED", "quote": OCCURS_QUOTE, "reason": "it says so"}
        ),
    )


def test_a_fresh_register_is_empty(direct_deploy):
    contract = _deployed(direct_deploy)

    assert contract.get_cover_ids()["ids"] == []
    assert contract.get_covers() == {}
    assert contract.get_policy_ids()["ids"] == []
    assert contract.get_ledger() == {"total_in": 0, "total_out": 0, "locked_total": 0}

    summary = contract.get_summary()
    assert summary["covers"] == 0
    assert summary["policies"] == 0
    assert summary["paid"] == 0
    assert summary["lapsed"] == 0


def test_covers_and_policies_are_listed_in_order(
    direct_vm, direct_deploy, direct_alice, direct_bob, direct_owner
):
    contract = _deployed(direct_deploy)

    first = _cover(direct_vm, contract, direct_alice, ref="a")
    second = _cover(direct_vm, contract, direct_owner, ref="b")
    _policy(direct_vm, contract, direct_bob, first, ref="p-a")
    _policy(direct_vm, contract, direct_bob, second, ref="p-b")

    assert contract.get_cover_ids()["ids"] == ["in-1", "in-2"]
    assert contract.get_policy_ids()["ids"] == ["ip-1", "ip-2"]

    covers = contract.get_covers()
    assert len(covers) == 2
    assert covers["in-1"]["status"] == "OPEN"
    assert covers["in-1"]["policies"] == ["ip-1"]
    assert covers["in-1"]["premiums"] == PREMIUM


def test_a_settled_policy_reports_its_quote(
    direct_vm, direct_deploy, direct_alice, direct_bob, direct_owner
):
    contract = _deployed(direct_deploy)
    cover_id = _cover(direct_vm, contract, direct_alice)
    policy_id = _policy(direct_vm, contract, direct_bob, cover_id)

    _mock_reading(direct_vm)
    direct_vm.sender = direct_owner
    contract.settle_policy(policy_id)

    policy = contract.get_policy(policy_id)
    assert policy["status"] == "PAID"
    assert policy["paid"] == 400
    assert policy["quote"] == OCCURS_QUOTE
    assert len(policy["digest"]) == 64

    cover = contract.get_cover(cover_id)
    assert cover["paid"] == 400
    assert cover["remaining"] == COVER + PREMIUM - 400


def test_unknown_ids_answer_nothing(direct_deploy, direct_alice):
    contract = _deployed(direct_deploy)

    assert contract.get_credit(direct_alice) == 0
    assert contract.get_balance() == 0


def test_the_rules_are_public(direct_deploy):
    contract = _deployed(direct_deploy)
    rules = contract.get_rules()

    assert rules["min_cover"] == 500
    assert rules["max_cover"] == 50000
    assert rules["min_premium"] == 10
    assert rules["max_premium"] == 2000
    assert rules["min_window"] == 60
    assert rules["max_attempts"] == 3
    assert rules["max_policies_per_cover"] == 20
    assert rules["min_quote_chars"] == 20
    assert set(rules["answers"]) == {"OCCURRED"}
    assert rules["statuses"] == ["OPEN", "CLOSED", "CANCELLED"]
    assert rules["policy_statuses"] == ["PENDING", "PAID", "LAPSED"]
