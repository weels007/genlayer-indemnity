"""Consensus: the bit is the whole decision.

A payout follows the bit, never prose. The quote and the digest are stored for a
reader and no later call reads them as a decision, so two validators that read the
same page must produce the same bit, and a validator that cannot read the page
refuses rather than guessing.
"""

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


def _mock_page(direct_vm):
    direct_vm.mock_web(
        r".*evidence\.example\.com/occurs.*", {"status": 200, "body": OCCURS_PAGE}
    )


def _mock_answer(direct_vm, answer="OCCURRED"):
    direct_vm.mock_llm(
        r"(?s).*\[\[INDEMNITY_READING\]\].*evidence\.example\.com/occurs.*",
        json.dumps(
            {
                "answer": answer,
                "quote": OCCURS_QUOTE if answer == "OCCURRED" else "",
                "reason": "the page says so",
            }
        ),
    )


def _settled(direct_vm, direct_deploy, insurer, holder, caller):
    contract = _deployed(direct_deploy)
    direct_vm.sender = insurer
    direct_vm.value = COVER
    cover_id = contract.open_cover(TERMS, 3600, "cover-ref-1")
    direct_vm.value = 0
    contract.authorize_claim(cover_id, CLAIM, OCCURS, 400, PREMIUM)

    direct_vm.sender = holder
    direct_vm.value = PREMIUM
    policy_id = contract.buy_policy(
        cover_id, CLAIM, OCCURS, 400, "policy-ref-1"
    )
    direct_vm.value = 0

    _mock_page(direct_vm)
    _mock_answer(direct_vm)

    direct_vm.sender = caller
    contract.settle_policy(policy_id)
    return contract, policy_id


def test_a_validator_accepts_the_same_bit(
    direct_vm, direct_deploy, direct_alice, direct_bob, direct_owner
):
    contract, policy_id = _settled(
        direct_vm, direct_deploy, direct_alice, direct_bob, direct_owner
    )

    assert contract.get_policy(policy_id)["status"] == "PAID"
    assert direct_vm.run_validator() is True


def test_a_validator_rejects_a_different_bit(
    direct_vm, direct_deploy, direct_alice, direct_bob, direct_owner
):
    _settled(direct_vm, direct_deploy, direct_alice, direct_bob, direct_owner)

    direct_vm.clear_mocks()
    _mock_page(direct_vm)
    _mock_answer(direct_vm, answer="SILENT")

    assert direct_vm.run_validator() is False


def test_a_validator_refuses_when_it_cannot_read_the_page(
    direct_vm, direct_deploy, direct_alice, direct_bob, direct_owner
):
    _settled(direct_vm, direct_deploy, direct_alice, direct_bob, direct_owner)

    # No page and no model: the validator cannot reproduce the bit.
    direct_vm.clear_mocks()

    assert direct_vm.run_validator() is False
