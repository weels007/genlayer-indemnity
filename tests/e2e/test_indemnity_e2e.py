"""Indemnity end to end on the deployed register: the money paths around a claim.

No model is called here on purpose — the Studio suite covers the readings. This one
covers the refusals and the exits: a cap below the floor, the credit taken back, a
duplicate reference, a premium below the floor, a payout above the cap, a cover
closed before its window, and a cancel that returns the whole cap.

A reference is caller-scoped and permanent, so every reference carries the run's
start time.

    pytest tests/e2e -v -s
"""

import json
import re
import sys
import time
from pathlib import Path

import pytest
from genlayer_py import create_client, studionet

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from wallet import load_account  # noqa: E402

DEPLOYMENT_PATH = ROOT / "deployment.json"
ADDRESS_VALUE = re.compile(r"0x[0-9a-fA-F]{40}")

POLL_INTERVAL = 10_000
POLL_RETRIES = 60
RETRY_PAUSE = 20

# See the Studio suite: the network has been asking more than its client quotes,
# so a send reverted at the EVM step is tried again with a larger fee deposit.
SEND_ATTEMPTS = 3

COVER = 600
PREMIUM = 50
# The insurer's approval carries this payout, so a refused buy below has a
# different claim to present: it is the payout the cover still holds.
PAYOUT = 400
# One below the floor the contract enforces, which is what makes a call a credit.
BELOW_FLOOR = 499

CLAIM = "The project shipped version 1.0 of its software."
BASE = "https://raw.githubusercontent.com/weels007/genlayer-indemnity/main/testdata/"
OCCURS_URL = BASE + "occurs.txt"

RUN = str(time.time_ns())


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------


def _deployment() -> dict:
    if not DEPLOYMENT_PATH.exists():
        pytest.skip("no deployment.json yet; run the Deploy Contract workflow first")
    payload = json.loads(DEPLOYMENT_PATH.read_text(encoding="utf-8"))
    address = str(payload.get("address", "")).strip()
    if not ADDRESS_VALUE.fullmatch(address):
        pytest.skip(f"deployment.json has no usable address: {address!r}")
    return payload


@pytest.fixture(scope="module")
def contract() -> str:
    payload = _deployment()
    print(f"\n[indemnity-e2e] contract {payload['address']}")
    return payload["address"]


@pytest.fixture(scope="module")
def account():
    return load_account("tester1")


@pytest.fixture(scope="module")
def client(account):
    return create_client(studionet, account=account)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _succeeded(result) -> bool:
    if not isinstance(result, dict):
        return False
    if result.get("status_name") not in ("ACCEPTED", "FINALIZED"):
        return False
    leader = (result.get("consensus_data") or {}).get("leader_receipt")
    if isinstance(leader, list):
        leader = leader[0] if leader else None
    if isinstance(leader, dict):
        return leader.get("execution_result") == "SUCCESS"
    return str(result.get("tx_execution_result_name", "")) == "FINISHED_WITH_RETURN"


def _definite_rollback(result) -> bool:
    if not isinstance(result, dict):
        return False
    leader = (result.get("consensus_data") or {}).get("leader_receipt")
    if isinstance(leader, list):
        leader = leader[0] if leader else None
    return isinstance(leader, dict) and leader.get("execution_result") == "ERROR"


def _undecided(result) -> bool:
    """True when the network never decided the call, so it wrote nothing at all."""
    if not isinstance(result, dict):
        return True
    return result.get("status_name") not in ("ACCEPTED", "FINALIZED")


def _fees(client, factor: int):
    """The quoted fee distribution with the deposit multiplied, or None."""
    try:
        estimate = client.estimate_transaction_fees()
    except Exception:
        return None
    distribution = estimate.get("distribution")
    fee_value = estimate.get("feeValue")
    if not distribution or not fee_value:
        return None
    return {"distribution": distribution, "feeValue": int(fee_value) * factor}


def _attempt(client, account, contract, method, args=None, value=0):
    last = None
    for attempt in range(SEND_ATTEMPTS):
        # This suite is the money paths, and every call in it carries value:
        # Studio's quoted fee comes up short for those, so the first send already
        # deposits twice the quote and later sends multiply it.
        fees = _fees(client, 2 ** (attempt + 1))
        try:
            tx_hash = client.write_contract(
                contract,
                method,
                args=args or [],
                value=value,
                account=account,
                fees=fees,
            )
            receipt = client.wait_for_transaction_receipt(
                tx_hash, retries=POLL_RETRIES, interval=POLL_INTERVAL
            )
            if _undecided(receipt) and attempt < SEND_ATTEMPTS - 1:
                # The network decided nothing, so nothing was written: the call is
                # sent again rather than read as a refusal or a success.
                print(f"  {method}: the call reached no decision, sending it again")
                time.sleep(RETRY_PAUSE)
                continue
            return receipt
        except Exception as error:
            last = error
            if "reverted" not in str(error).lower() or attempt == SEND_ATTEMPTS - 1:
                return error
            print(
                f"  {method}: the network reverted the send; trying again with a "
                f"deposit of {2 ** (attempt + 1)}x the quoted fee"
            )
            time.sleep(RETRY_PAUSE)
    return last


def _expect_ok(client, account, contract, method, args=None, value=0, verify=None):
    result = None
    for attempt in range(3):
        result = _attempt(client, account, contract, method, args, value)
        if _succeeded(result):
            return result
        if verify is not None and verify():
            return result
        if _definite_rollback(result):
            raise AssertionError(f"{method} was refused: {result}")
        if attempt < 2:
            print(f"  {method} did not reach consensus, retrying")
            time.sleep(RETRY_PAUSE)
    raise AssertionError(f"{method} did not reach consensus: {result}")


def _read(client, contract, method, args=None):
    last = None
    for attempt in range(3):
        try:
            return client.read_contract(contract, method, args=args or [])
        except Exception as error:
            last = error
            if attempt < 2:
                print(f"  {method} read failed, retrying: {error}")
                time.sleep(RETRY_PAUSE)
    raise last


def _cover(client, contract, cover_id):
    return _read(client, contract, "get_cover", [cover_id])


def _cover_ids(client, contract):
    return list(_read(client, contract, "get_cover_ids").get("ids", []))


def _policy_ids(client, contract):
    return list(_read(client, contract, "get_policy_ids").get("ids", []))


def _ledger(client, contract):
    return _read(client, contract, "get_ledger")


def _credit(client, contract, who):
    return int(_read(client, contract, "get_credit", [who.address]))


def _credit_reaches(client, contract, who, expected, attempts=6, step=5):
    """Read a credit until it reaches `expected`, and return the last value read.

    A read straight after a decided receipt can still be answered by a replica that
    has not caught up with it, so a credit that just landed is polled before it is
    believed — and one that never landed is still reported as short.
    """
    last = _credit(client, contract, who)
    for _ in range(attempts):
        if last >= expected:
            return last
        time.sleep(step)
        last = _credit(client, contract, who)
    return last


def _balance(client, contract):
    return int(_read(client, contract, "get_balance"))


def _invariant_holds(client, contract) -> bool:
    ledger = _ledger(client, contract)
    return int(ledger["total_in"]) == int(ledger["total_out"]) + int(
        ledger["locked_total"]
    )


def _wait_balance_drop(client, contract, before, amount, attempts=30, step=5):
    last = _balance(client, contract)
    for _ in range(attempts):
        if before - last == amount:
            return last
        time.sleep(step)
        last = _balance(client, contract)
    return last


def _open(client, insurer, contract, ref, value=COVER, window=3600, authorize=OCCURS_URL):
    before = len(_cover_ids(client, contract))
    _expect_ok(
        client,
        insurer,
        contract,
        "open_cover",
        [OCCURS_URL, window, f"{ref}-{RUN}"],
        value=value,
        verify=lambda: len(_cover_ids(client, contract)) > before,
    )
    ids = _cover_ids(client, contract)
    assert len(ids) > before, "the cover was not opened"
    if authorize:
        _expect_ok(
            client,
            insurer,
            contract,
            "authorize_claim",
            [ids[-1], CLAIM, authorize, PAYOUT, PREMIUM],
        )
    return ids[-1]


# ---------------------------------------------------------------------------
# the refusals and the exits
# ---------------------------------------------------------------------------


def test_01_the_register_is_live(client, contract):
    rules = _read(client, contract, "get_rules")
    assert int(rules["min_cover"]) == 500
    assert int(rules["min_premium"]) == 10
    assert _invariant_holds(client, contract)


def test_02_a_cap_below_the_floor_is_a_credit(client, account, contract):
    before = len(_cover_ids(client, contract))
    credit_before = _credit(client, contract, account)

    result = _attempt(
        client,
        account,
        contract,
        "open_cover",
        [OCCURS_URL, 3600, f"e2e-floor-{RUN}"],
        BELOW_FLOOR,
    )
    assert len(_cover_ids(client, contract)) == before, (
        "a cap below the floor opened a cover: " f"{result}"
    )

    # A payable call is never reverted once value is attached: the contract
    # records a credit and answers "credit", so the batch is a successful call.
    assert _credit_reaches(
        client, contract, account, credit_before + BELOW_FLOOR
    ) == (credit_before + BELOW_FLOOR)
    assert _invariant_holds(client, contract)


def test_03_the_credit_is_taken_back(client, account, contract):
    credit = _credit(client, contract, account)
    assert credit > 0, "there is no credit to take back"

    ledger_before = _ledger(client, contract)
    _expect_ok(
        client,
        account,
        contract,
        "withdraw_credit",
        verify=lambda: _credit(client, contract, account) == 0,
    )

    assert _credit(client, contract, account) == 0
    ledger_after = _ledger(client, contract)
    moved = int(ledger_after["total_out"]) - int(ledger_before["total_out"])
    assert moved == credit, f"the credit left as {moved}, expected {credit}"
    assert _invariant_holds(client, contract)


def test_04_a_duplicate_reference_is_a_credit(client, account, contract):
    ref = "e2e-duplicate"
    cover_id = _open(client, account, contract, ref)
    assert cover_id

    before = len(_cover_ids(client, contract))
    credit_before = _credit(client, contract, account)

    result = _attempt(
        client,
        account,
        contract,
        "open_cover",
        [OCCURS_URL, 3600, f"{ref}-{RUN}"],
        COVER,
    )
    assert len(_cover_ids(client, contract)) == before, (
        "a duplicate reference opened a second cover: " f"{result}"
    )
    assert _credit_reaches(client, contract, account, credit_before + COVER) == (
        credit_before + COVER
    )
    assert _invariant_holds(client, contract)


def test_05_a_premium_below_the_floor_is_a_credit(client, account, contract):
    cover_id = _open(client, account, contract, "e2e-premium")

    before = len(_policy_ids(client, contract))
    credit_before = _credit(client, contract, account)

    result = _attempt(
        client,
        account,
        contract,
        "buy_policy",
        [cover_id, CLAIM, OCCURS_URL, 400, f"e2e-small-{RUN}"],
        9,
    )
    assert len(_policy_ids(client, contract)) == before, (
        "a premium below the floor bought a policy: " f"{result}"
    )
    assert _credit_reaches(client, contract, account, credit_before + 9) == (
        credit_before + 9
    )
    assert _invariant_holds(client, contract)


def test_06_a_payout_above_the_cap_is_a_credit(client, account, contract):
    cover_id = _open(client, account, contract, "e2e-over")

    before = len(_policy_ids(client, contract))
    credit_before = _credit(client, contract, account)
    cap = int(_cover(client, contract, cover_id)["cap"])

    result = _attempt(
        client,
        account,
        contract,
        "buy_policy",
        [cover_id, CLAIM, OCCURS_URL, cap + 1, f"e2e-over-{RUN}"],
        50,
    )
    assert len(_policy_ids(client, contract)) == before, (
        "a claim above the cap bought a policy: " f"{result}"
    )
    assert _credit_reaches(client, contract, account, credit_before + 50) == (
        credit_before + 50
    )
    assert _invariant_holds(client, contract)


def test_07_a_cover_is_not_closed_before_its_window(client, account, contract):
    cover_id = _open(client, account, contract, "e2e-early", window=3600)

    result = _attempt(client, account, contract, "close_cover", [cover_id])
    assert not _succeeded(result), (
        "a cover was closed before its window: " f"{result}"
    )

    assert _cover(client, contract, cover_id)["status"] == "OPEN"
    assert _invariant_holds(client, contract)


def test_08_the_insurer_cancels_and_the_cap_comes_back(client, account, contract):
    cover_id = _open(client, account, contract, "e2e-cancel")

    balance_before = _balance(client, contract)
    ledger_before = _ledger(client, contract)

    _expect_ok(
        client,
        account,
        contract,
        "cancel_cover",
        [cover_id],
        verify=lambda: _cover(client, contract, cover_id)["status"] == "CANCELLED",
    )

    record = _cover(client, contract, cover_id)
    assert record["status"] == "CANCELLED"
    assert record["premiums"] == 0

    ledger_after = _ledger(client, contract)
    moved = int(ledger_after["total_out"]) - int(ledger_before["total_out"])
    assert moved == COVER, f"the cap left as {moved}, expected {COVER}"

    after = _wait_balance_drop(client, contract, balance_before, COVER)
    assert balance_before - after == COVER
    assert _invariant_holds(client, contract)
