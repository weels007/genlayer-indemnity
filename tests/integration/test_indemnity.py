"""Indemnity on studionet: one cover, its claims, and the exits.

The register has no owner and no reset, so every assertion is a delta — a count, a
ledger total, a real balance — and the suite tolerates covers and credits left
behind by an earlier run.

A live committee cannot be ordered to prove an event, so each claim asserts the law
for whichever reading appears and reports it: a proven claim pays what the cover
still holds, and a claim nobody could prove pays nothing.

    pytest tests/integration -v -s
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

# Studio has been asking more than the fee its own client quotes: a send carrying
# only the quote comes back reverted at the EVM step, before any contract code
# runs, and the same send with a larger deposit goes through.
SEND_ATTEMPTS = 3

COVER = 600
PREMIUM = 50
PAYOUT = 400
ATTEMPTS = 3

CLAIM = "The project shipped version 1.0 of its software."

BASE = "https://raw.githubusercontent.com/weels007/genlayer-indemnity/main/testdata/"
OCCURS_URL = BASE + "occurs.txt"
UNGROUNDABLE_URL = BASE + "ungroundable.txt"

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
def deployment() -> dict:
    return _deployment()


@pytest.fixture(scope="module")
def contract(deployment) -> str:
    print(f"\n[indemnity] contract {deployment['address']}")
    return deployment["address"]


@pytest.fixture(scope="module")
def account():
    return load_account("tester1")


@pytest.fixture(scope="module")
def opponent(account):
    """A second funded wallet. Without one there is nothing to be a stranger with."""
    try:
        other = load_account("tester2")
    except SystemExit:
        pytest.skip("no second wallet is configured; a stranger needs one")
    if _hex(other.address) == _hex(account.address):
        pytest.skip("the second wallet is the deployer; a stranger needs another")
    return other


@pytest.fixture(scope="module")
def client(account):
    return create_client(studionet, account=account)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _hex(value) -> str:
    return str(value).lower().replace("0x", "")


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
        fees = None if attempt == 0 else _fees(client, 2**attempt)
        try:
            tx_hash = client.write_contract(
                contract,
                method,
                args=args or [],
                value=value,
                account=account,
                fees=fees,
            )
            return client.wait_for_transaction_receipt(
                tx_hash, retries=POLL_RETRIES, interval=POLL_INTERVAL
            )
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


def _refusal(client, account, contract, method, args=None, value=0, credit=None):
    """Send a call the contract must refuse, and return the receipt that shows it.

    A receipt the network never decided changed nothing, so the call is sent again;
    a decided receipt is never sent twice, so one refusal cannot be credited twice.
    The credit is then read a few times, because a read straight after a receipt
    can still be answered by a replica that has not caught up with it.
    """
    result = None
    for attempt in range(3):
        result = _attempt(client, account, contract, method, args, value)
        if isinstance(result, dict) and result.get("status_name") in (
            "ACCEPTED",
            "FINALIZED",
        ):
            break
        if attempt < 2:
            print(f"  {method}: the call was not decided, sending it again")
            time.sleep(RETRY_PAUSE)
    assert isinstance(result, dict) and result.get("status_name") in (
        "ACCEPTED",
        "FINALIZED",
    ), f"{method} never reached a decision: {result}"

    if credit is not None:
        for _ in range(3):
            if _credit(client, contract, account) >= credit:
                break
            time.sleep(RETRY_PAUSE)
    return result


def _read(client, contract, method, args=None):
    """Read a view, retrying a provider hiccup (a 502 is not an answer)."""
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


def _policy(client, contract, policy_id):
    return _read(client, contract, "get_policy", [policy_id])


def _cover_ids(client, contract):
    return list(_read(client, contract, "get_cover_ids").get("ids", []))


def _policy_ids(client, contract):
    return list(_read(client, contract, "get_policy_ids").get("ids", []))


def _ledger(client, contract):
    return _read(client, contract, "get_ledger")


def _balance(client, contract):
    return int(_read(client, contract, "get_balance"))


def _summary(client, contract):
    return _read(client, contract, "get_summary")


def _credit(client, contract, who):
    return int(_read(client, contract, "get_credit", [who.address]))


def _invariant_holds(client, contract) -> bool:
    ledger = _ledger(client, contract)
    return int(ledger["total_in"]) == int(ledger["total_out"]) + int(
        ledger["locked_total"]
    )


def _wait_balance_drop(client, contract, before, amount, attempts=30, step=5):
    """Wait until the contract's real balance has fallen by exactly `amount`.

    An outgoing transfer is an external message that finalises after the call that
    emitted it, so the balance read straight after a call still shows the money
    inside the contract. Polling is the only way to see it leave.
    """
    last = _balance(client, contract)
    for _ in range(attempts):
        if before - last == amount:
            return last
        time.sleep(step)
        last = _balance(client, contract)
    return last


def _open_cover(
    client, insurer, contract, ref, value=COVER, window=3600, authorize=OCCURS_URL
):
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


def _buy_policy(
    client, holder, contract, cover_id, ref, url=UNGROUNDABLE_URL, payout=PAYOUT
):
    before = len(_policy_ids(client, contract))
    _expect_ok(
        client,
        holder,
        contract,
        "buy_policy",
        [cover_id, CLAIM, url, payout, f"{ref}-{RUN}"],
        value=PREMIUM,
        verify=lambda: len(_policy_ids(client, contract)) > before,
    )
    ids = _policy_ids(client, contract)
    assert len(ids) > before, "the policy was not bought"
    return ids[-1]


# ---------------------------------------------------------------------------
# the register, the claims, and the exits
# ---------------------------------------------------------------------------


def test_01_the_register_is_live(client, contract):
    rules = _read(client, contract, "get_rules")
    assert int(rules["min_cover"]) == 500
    assert int(rules["min_premium"]) == 10
    assert int(rules["min_window"]) == 60
    assert int(rules["max_attempts"]) == ATTEMPTS

    summary = _summary(client, contract)
    assert int(summary["covers"]) >= 0
    assert _invariant_holds(client, contract)


def test_02_a_claim_that_proves_nothing_pays_nothing(client, account, contract):
    """A page whose whole text is too short to quote can prove nothing.

    This is the one case a live committee is deterministic about: whatever the
    model answers, the quote cannot ground in that page, so the bit is `0`.
    """
    cover_id = _open_cover(
        client, account, contract, "e2e-ungroundable", authorize=UNGROUNDABLE_URL
    )
    policy_id = _buy_policy(client, account, contract, cover_id, "e2e-unproven")

    ledger_before = _ledger(client, contract)
    lapsed_before = int(_summary(client, contract)["lapsed"])

    _expect_ok(
        client,
        account,
        contract,
        "settle_policy",
        [policy_id],
        verify=lambda: int(_policy(client, contract, policy_id)["attempts"]) > 0,
    )

    policy = _policy(client, contract, policy_id)
    assert policy["attempts"] == 1
    assert policy["paid"] == 0
    assert policy["status"] == "PENDING"
    assert policy["quote"] == ""

    ledger_after = _ledger(client, contract)
    assert int(ledger_after["total_out"]) == int(ledger_before["total_out"])
    assert _invariant_holds(client, contract)
    assert int(_summary(client, contract)["lapsed"]) == lapsed_before


def test_03_the_attempts_then_it_lapses(client, account, contract):
    """After three settlements a claim nobody could prove lapses, moving nothing."""
    policy_id = [item for item in _policy_ids(client, contract)][-1]
    policy = _policy(client, contract, policy_id)
    assert policy["status"] == "PENDING", "there is no pending claim to lapse"

    ledger_before = _ledger(client, contract)
    lapsed_before = int(_summary(client, contract)["lapsed"])

    for _ in range(ATTEMPTS - int(policy["attempts"])):
        _expect_ok(
            client,
            account,
            contract,
            "settle_policy",
            [policy_id],
            verify=lambda: int(_policy(client, contract, policy_id)["attempts"]) > 0,
        )

    policy = _policy(client, contract, policy_id)
    assert policy["status"] == "LAPSED"
    assert policy["paid"] == 0
    assert int(_summary(client, contract)["lapsed"]) == lapsed_before + 1

    ledger_after = _ledger(client, contract)
    assert int(ledger_after["total_out"]) == int(ledger_before["total_out"])
    assert _invariant_holds(client, contract)


def test_04_a_stranger_cannot_touch_the_pool(client, account, opponent, contract):
    cover_id = _open_cover(client, account, contract, "e2e-stranger")

    result = _attempt(client, opponent, contract, "close_cover", [cover_id])
    assert not _succeeded(result), f"a stranger closed the cover: {result}"

    result = _attempt(client, opponent, contract, "cancel_cover", [cover_id])
    assert not _succeeded(result), f"a stranger cancelled the cover: {result}"

    record = _cover(client, contract, cover_id)
    assert record["status"] == "OPEN"
    assert _invariant_holds(client, contract)


def test_05_the_reading_is_consistent_with_the_money(client, account, contract):
    """Whatever the committee reads, the payout is what the cover still holds."""
    cover_id = _open_cover(client, account, contract, "e2e-consistent")
    policy_id = _buy_policy(
        client, account, contract, cover_id, "e2e-proven", url=OCCURS_URL
    )

    ledger_before = _ledger(client, contract)
    paid_before = int(_summary(client, contract)["paid"])

    _expect_ok(
        client,
        account,
        contract,
        "settle_policy",
        [policy_id],
        verify=lambda: int(_policy(client, contract, policy_id)["attempts"]) > 0,
    )

    policy = _policy(client, contract, policy_id)
    cover = _cover(client, contract, cover_id)
    ledger_after = _ledger(client, contract)
    moved = int(ledger_after["total_out"]) - int(ledger_before["total_out"])

    if policy["status"] == "PAID":
        assert policy["quote"], "a paid claim kept no quote"
        assert policy["paid"] == PAYOUT
        assert moved == policy["paid"]
        assert int(cover["paid"]) == policy["paid"]
        assert int(_summary(client, contract)["paid"]) == paid_before + 1
    else:
        # A page the committee would not read as proof: an attempt, no money.
        assert policy["attempts"] == 1
        assert policy["paid"] == 0
        assert moved == 0

    assert _invariant_holds(client, contract)


def test_06_the_insurer_closes_after_the_window(client, account, contract):
    """An expired cover with no claim on it goes back to its insurer, in full."""
    cover_id = _open_cover(client, account, contract, "e2e-close", window=60)

    balance_before = _balance(client, contract)
    ledger_before = _ledger(client, contract)

    # The window is the shortest the contract allows, and `close_cover` reads the
    # transaction's own clock, so this waits it out once rather than guessing.
    time.sleep(75)

    _expect_ok(
        client,
        account,
        contract,
        "close_cover",
        [cover_id],
        verify=lambda: _cover(client, contract, cover_id)["status"] == "CLOSED",
    )

    record = _cover(client, contract, cover_id)
    assert record["status"] == "CLOSED"
    assert record["policy_count"] == 0

    ledger_after = _ledger(client, contract)
    moved = int(ledger_after["total_out"]) - int(ledger_before["total_out"])
    assert moved == COVER

    after = _wait_balance_drop(client, contract, balance_before, COVER)
    assert balance_before - after == COVER
    assert _invariant_holds(client, contract)


def test_07_an_unauthorized_claim_cannot_drain_the_cover(
    client, account, opponent, contract
):
    """A claim the insurer never bound cannot be paid: the stranger's premium comes
    back as a credit, no policy is written, and the cap stays exactly where it was."""
    cover_id = _open_cover(
        client, account, contract, "e2e-unauthorized", authorize=None
    )

    policies_before = len(_policy_ids(client, contract))
    credit_before = _credit(client, contract, opponent)
    paid_before = int(_summary(client, contract)["paid"])

    result = _refusal(
        client,
        opponent,
        contract,
        "buy_policy",
        [cover_id, CLAIM, UNGROUNDABLE_URL, PAYOUT, f"e2e-unapproved-{RUN}"],
        PREMIUM,
        credit=credit_before + PREMIUM,
    )

    assert len(_policy_ids(client, contract)) == policies_before, (
        f"an unauthorized claim wrote a policy: {result}"
    )
    assert _credit(client, contract, opponent) == credit_before + PREMIUM, (
        "the refused premium was not left as a credit: " f"{result}"
    )

    record = _cover(client, contract, cover_id)
    assert record["status"] == "OPEN"
    assert record["policy_count"] == 0
    assert int(record["paid"]) == 0

    assert int(_summary(client, contract)["paid"]) == paid_before
    assert _invariant_holds(client, contract)
