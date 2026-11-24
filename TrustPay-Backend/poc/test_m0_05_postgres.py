"""M0-05 service acceptance tests against disposable PostgreSQL 16."""

from datetime import datetime, timedelta
from uuid import UUID, uuid4

import pytest
from psycopg.errors import CheckViolation
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from check_m0_02 import mock_adapter
from m0_contact_graph import build_contact_graph
from m0_transfer import POLICY_VERSION, TransferError, digest
from m0_transfer_harness import TRANSFER_CASE, assert_no_financial_write, database, evidence, harness

pytestmark = pytest.mark.asyncio


async def test_m0_text_01_draft_only(harness):
    before = harness.snapshot()
    draft = await harness.draft()
    expected = harness.fixture["cases"]["M0-TEXT-01"]["expected"]["draft"]
    assert draft["outcome"] == "DRAFT_READY" and draft["status"] == "AWAITING_CONFIRMATION"
    assert draft["version"] == 1 and draft["confirmationPending"] is False and draft["transactionId"] is None
    assert draft["recipient"]["id"] == str(harness.contact_ids[expected["recipientContactAlias"]])
    assert (draft["amountVnd"], draft["feeVnd"], draft["totalVnd"], draft["currency"]) == (expected["amountVnd"], 0, 50000, "VND")
    assert datetime.fromisoformat(draft["expiresAt"]) - datetime.fromisoformat(draft["createdAt"]) == timedelta(minutes=10)
    assert "destinationWalletId" not in draft
    with harness.reader.connect() as db:
        snapshot, hash_ = db.execute(text("SELECT snapshot_data, snapshot_hash FROM draft_versions")).one()
        assert snapshot["schemaVersion"] == 1 and digest(snapshot) == hash_
    after = harness.snapshot()
    assert (after["drafts"], after["versions"], after["confirmation_requests"], after["mandates"], after["audit"]) == (1, 1, 0, 0, 0)
    assert_no_financial_write(harness, before, after)
    evidence("M0-TEXT-01", "DRAFT_READY", before, after)


async def test_m0_text_02_missing_amount_and_unresolved_contact(harness):
    before = harness.snapshot()
    assert await harness.draft("M0-TEXT-02") is None
    turn = build_contact_graph(mock_adapter, harness.gateway).invoke(
        {"text": harness.fixture["cases"]["M0-TEXT-01"]["input"]["text"]}, context=harness.contexts["A"]
    )
    turn.pop("resolution")
    assert await harness.service.create_from_turn(harness.contexts["A"], turn) is None
    after = harness.snapshot()
    assert before == after
    evidence("M0-TEXT-02 / unresolved contact", "NO_DRAFT", before, after)


async def test_m0_confirm_01_success(harness):
    initial = harness.snapshot()
    draft = await harness.draft()
    before = harness.snapshot()
    assert_no_financial_write(harness, initial, before)
    key = str(uuid4())
    result = await harness.confirm(draft, key)
    after = harness.snapshot()
    expected = harness.fixture["cases"][TRANSFER_CASE]["expected"]
    assert result["status"] == "SUCCEEDED" and result["reasonCode"] is None
    assert result["receipt"]["transactionId"] == result["transactionId"]
    assert result["receipt"]["draftId"] == draft["draftId"] and result["receipt"]["draftVersion"] == draft["version"]
    assert all(result["receipt"][field] == draft[field] for field in ("amountVnd", "feeVnd", "totalVnd", "recipient"))
    assert "destinationWalletId" not in result["receipt"]
    assert await harness.service.lookup(harness.contexts["A"], key) == result
    assert after["balances"] == expected["finalBalancesVnd"]
    assert (after["confirmation_requests"], after["mandates"], after["transactions"], after["ledger_entries"], after["receipts"]) == (
        1, 1, expected["newTransactionCount"], len(expected["ledgerEntries"]), expected["newReceiptCount"],
    )
    assert after["requests"] == [["SUCCEEDED", None]]
    assert after["mandateStatuses"] == ["CONSUMED"]
    assert after["auditEvents"] == [["ALLOWED", "TRANSFER_COMMITTED", POLICY_VERSION]]
    assert after["ledger"] == [
        ["DEBIT" if entry["deltaVnd"] < 0 else "CREDIT", entry["walletAlias"], abs(entry["deltaVnd"]),
         after["balances"][entry["walletAlias"]]]
        for entry in expected["ledgerEntries"]
    ]
    assert sum(after["balances"].values()) == sum(initial["balances"].values())
    evidence(TRANSFER_CASE, "SUCCEEDED", before, after)


@pytest.mark.parametrize(("case", "inputs", "code"), [
    ("M0-CONFIRM-02", {"session": None}, "AUTH_REQUIRED"),
    ("M0-CONFIRM-02", {"session": "B"}, "RESOURCE_NOT_FOUND"),
    ("M0-CONFIRM-03", {"wrong_pin": True}, "DEMO_PIN_INVALID"),
    ("M0-CONFIRM-03", {"version": 2}, "SNAPSHOT_CHANGED"),
], ids=["no-session", "wrong-session", "wrong-pin", "wrong-version"])
async def test_confirm_rejected_before_t1(harness, case, inputs, code):
    draft = await harness.draft()
    before = harness.snapshot()
    key = str(uuid4())
    with pytest.raises(TransferError, match=f"^{code}$"):
        await harness.confirm(draft, key, **inputs)
    with pytest.raises(TransferError, match="^RESOURCE_NOT_FOUND$"):
        await harness.service.lookup(harness.contexts["A"], key)
    after = harness.snapshot()
    assert_no_financial_write(harness, before, after)
    assert before == after
    evidence(case, code, before, after)


class StopAfterRegistration(Exception):
    pass


async def test_m0_confirm_04_t1_only(harness, monkeypatch):
    async def stop(*_):
        raise StopAfterRegistration

    monkeypatch.setattr(harness.service, "_after_registration", stop)
    draft = await harness.draft()
    before = harness.snapshot()
    key = str(uuid4())
    with pytest.raises(StopAfterRegistration):
        await harness.confirm(draft, key)
    pending = harness.snapshot()
    assert pending["requests"] == [["PENDING", None]]
    assert pending["mandateStatuses"] == ["ISSUED"] and pending["audit"] == 0
    assert (pending["confirmation_requests"], pending["mandates"]) == (1, 1)
    with harness.reader.connect() as db:
        assert db.execute(text("SELECT expires_at - issued_at FROM mandates")).scalar_one() == timedelta(seconds=120)
    lookup = await harness.service.lookup(harness.contexts["A"], key)
    assert lookup["status"] == "PENDING" and lookup["transactionId"] is None and lookup["receipt"] is None
    assert await harness.confirm(draft, key) == lookup
    with pytest.raises(TransferError, match="^DRAFT_CONFIRMATION_PENDING$"):
        await harness.confirm(draft, str(uuid4()))
    after = harness.snapshot()
    assert_no_financial_write(harness, before, after)
    assert pending == after
    evidence("M0-CONFIRM-04", "PENDING", before, after)


async def test_m0_confirm_05_rollback(harness):
    draft = await harness.draft()
    before = harness.snapshot()
    with harness.owner.begin() as db:
        db.exec_driver_sql("""
            CREATE FUNCTION m005_reject_debit() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                RAISE EXCEPTION 'Controlled M0-05 interruption after debit';
            END;
            $$;
            CREATE TRIGGER m005_fault AFTER UPDATE OF balance_vnd ON wallets
                FOR EACH ROW WHEN (NEW.balance_vnd < OLD.balance_vnd) EXECUTE FUNCTION m005_reject_debit();
        """)
    key = str(uuid4())
    try:
        result = await harness.confirm(draft, key)
        after = harness.snapshot()
    finally:
        with harness.owner.begin() as db:
            db.exec_driver_sql("DROP TRIGGER m005_fault ON wallets; DROP FUNCTION m005_reject_debit();")
    assert result["status"] == "FAILED" and result["reasonCode"] == "TRANSACTION_ROLLED_BACK"
    assert result["transactionId"] is None and result["receipt"] is None
    assert await harness.service.lookup(harness.contexts["A"], key) == result
    assert_no_financial_write(harness, before, after)
    assert after["requests"] == [["FAILED", "TRANSACTION_ROLLED_BACK"]]
    assert after["mandateStatuses"] == ["REVOKED"]
    assert after["auditEvents"] == [["FAILED", "TRANSACTION_ROLLED_BACK", POLICY_VERSION]]
    evidence("M0-CONFIRM-05", result["reasonCode"], before, after)


async def test_m0_confirm_06_replay(harness):
    draft = await harness.draft()
    key = str(uuid4())
    original = await harness.confirm(draft, key)
    before = harness.snapshot()
    assert original["status"] == "SUCCEEDED" and await harness.confirm(draft, key) == original
    with pytest.raises(TransferError, match="^IDEMPOTENCY_CONFLICT$"):
        await harness.confirm(draft, key, version=2)
    with pytest.raises(TransferError, match="^DRAFT_ALREADY_SUCCEEDED$"):
        await harness.confirm(draft, str(uuid4()))
    after = harness.snapshot()
    assert before == after
    assert (after["confirmation_requests"], after["mandates"], after["transactions"], after["ledger_entries"], after["receipts"]) == (1, 1, 1, 2, 1)
    evidence("M0-CONFIRM-06", "SUCCEEDED_REPLAY / IDEMPOTENCY_CONFLICT / DRAFT_ALREADY_SUCCEEDED", before, after)


@pytest.mark.parametrize("missing", ["credit", "receipt"])
async def test_db_05_rejects_incomplete_commit(harness, monkeypatch, missing):
    async def stop(*ids):
        nonlocal execution_ids
        execution_ids = ids
        raise StopAfterRegistration

    execution_ids = None
    monkeypatch.setattr(harness.service, "_after_registration", stop)
    draft = await harness.draft()
    with pytest.raises(StopAfterRegistration):
        await harness.confirm(draft, str(uuid4()))
    before = harness.snapshot()
    trigger = {
        "credit": ("ledger_entries", "WHEN (NEW.direction = 'CREDIT')"),
        "receipt": ("receipts", ""),
    }
    table, condition = trigger[missing]
    with harness.owner.begin() as db:
        db.exec_driver_sql("""
            CREATE FUNCTION m005_omit_insert() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                RETURN NULL;
            END;
            $$;
        """)
        db.exec_driver_sql(f"""
            CREATE TRIGGER m005_omit BEFORE INSERT ON {table} FOR EACH ROW
                {condition} EXECUTE FUNCTION m005_omit_insert()
        """)
    try:
        with pytest.raises(IntegrityError) as error:
            await harness.service._execute_transfer(*execution_ids)
        assert isinstance(error.value.orig, CheckViolation)
        assert error.value.orig.diag.constraint_name == "complete_transfer"
        assert error.value.statement is None  # The failure came from COMMIT.
        after = harness.snapshot()
    finally:
        with harness.owner.begin() as db:
            db.exec_driver_sql(f"DROP TRIGGER m005_omit ON {table}; DROP FUNCTION m005_omit_insert();")
    assert_no_financial_write(harness, before, after)
    assert before == after
    evidence(f"DB-05 missing {missing}", "complete_transfer / 23514", before, after)


async def test_pin_quota_reserves_before_argon2(harness):
    draft = await harness.draft()
    before = harness.snapshot()
    for _ in range(5):
        with pytest.raises(TransferError, match="^DEMO_PIN_INVALID$"):
            await harness.confirm(draft, str(uuid4()), wrong_pin=True)
    with pytest.raises(TransferError, match="^PIN_RATE_LIMITED$"):
        await harness.confirm(draft, str(uuid4()))
    after = harness.snapshot()
    with harness.reader.connect() as db:
        assert db.execute(text("SELECT count(*) FROM pin_attempts")).scalar_one() == 5
    assert before == after
    evidence("PIN quota", "PIN_RATE_LIMITED", before, after)


async def test_strict_confirmation_schema(harness):
    draft = await harness.draft()
    before = harness.snapshot()
    for key, body in [
        (str(uuid4()), {"expectedVersion": 1, "demoPin": harness.pin, "amountVnd": 50000}),
        (str(uuid4()), {"expectedVersion": "1", "demoPin": harness.pin}),
        (str(uuid4()), {"expectedVersion": 1}),
        ("invalid-key", {"expectedVersion": 1, "demoPin": harness.pin}),
    ]:
        with pytest.raises(TransferError, match="^INVALID_REQUEST$"):
            await harness.service.confirm(harness.contexts["A"], UUID(draft["draftId"]), key, body)
    after = harness.snapshot()
    assert before == after
    evidence("Confirm schema", "INVALID_REQUEST", before, after)


async def test_migration_role_and_runtime_grants(harness):
    with harness.reader.connect() as db:
        grants = db.execute(text("""
            SELECT current_user, pg_get_userbyid(relowner), rolsuper, rolcreaterole, rolcreatedb,
                   has_schema_privilege(current_user, 'public', 'CREATE'),
                   has_table_privilege('wallets', 'TRUNCATE'),
                   has_any_column_privilege('draft_versions', 'UPDATE'),
                   has_any_column_privilege('transactions', 'UPDATE'),
                   has_table_privilege('ledger_entries', 'DELETE'),
                   has_any_column_privilege('receipts', 'UPDATE')
              FROM pg_class JOIN pg_roles ON rolname = current_user
             WHERE pg_class.oid = 'draft_versions'::regclass
            """)).one()
        assert grants == ("m005_service", "m005_migrator", False, False, False, False, False, False, False, False, False)
