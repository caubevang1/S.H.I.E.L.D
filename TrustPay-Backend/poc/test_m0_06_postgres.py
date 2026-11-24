"""M0-06 snapshot binding tests against disposable PostgreSQL 16."""

import asyncio
import json
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from m0_transfer import POLICY_VERSION, TransferError, digest
from m0_transfer_harness import FINANCIAL_TABLES, TRANSFER_CASE, database, harness

pytestmark = pytest.mark.asyncio


def observe(harness, draft_id):
    snapshot = harness.snapshot()
    with harness.reader.connect() as db:
        params = {"draft_id": draft_id}
        draft = db.execute(text("SELECT * FROM transaction_drafts WHERE id = :draft_id"), params).mappings().one()
        versions = db.execute(text("""
            SELECT * FROM draft_versions WHERE draft_id = :draft_id ORDER BY version
            """), params).mappings().all()
        attempt = db.execute(text("""
            SELECT r.id AS request_id, r.draft_version, m.id AS mandate_id, m.consumed_at,
                   e.request_id IS NOT NULL AS audit_linked, e.transaction_id IS NOT NULL AS audit_has_transaction
              FROM confirmation_requests r
              JOIN mandates m ON (m.session_id, m.request_id) = (r.session_id, r.id)
              LEFT JOIN security_events e ON (e.session_id, e.request_id) = (r.session_id, r.id)
             WHERE r.draft_id = :draft_id
            """), params).mappings().one_or_none()
    return snapshot, draft, versions, attempt


def finance_delta(before, after):
    return {
        **{table: after[table] - before[table] for table in FINANCIAL_TABLES},
        "balances": {alias: after["balances"][alias] - balance for alias, balance in before["balances"].items()},
    }


def report(harness, case, result, stages):
    aliases = {contact_id: alias for alias, contact_id in harness.contact_ids.items()}
    wallets = {wallet_id: alias for alias, wallet_id in harness.wallet_ids.items()}
    start, _, approved, _ = stages["S0"]
    record = {"case": case, "result": [result["status"], result["reasonCode"]], "stages": {}}
    for name, (db, draft, versions, attempt) in stages.items():
        record["stages"][name] = {
            **db,
            "currentVersion": draft["current_version"],
            "draftStatus": draft["status"],
            "approvedVersionUnchanged": versions[0] == approved[0],
            "versions": [
                {"version": version["version"], "contact": aliases[version["contact_id"]],
                 "wallet": wallets[version["destination_wallet_id"]], "amountVnd": version["amount_vnd"],
                 "feeVnd": version["fee_vnd"], "totalVnd": version["total_vnd"],
                 "canonicalHashValid": digest(version["snapshot_data"]) == version["snapshot_hash"]}
                for version in versions
            ],
            "hashesDiffer": len(versions) > 1 and versions[0]["snapshot_hash"] != versions[1]["snapshot_hash"],
            "requestVersion": attempt["draft_version"] if attempt else None,
            "auditLinked": bool(attempt and attempt["audit_linked"]),
            "auditHasTransaction": bool(attempt and attempt["audit_has_transaction"]),
            "deltaFromS0": finance_delta(start, db),
        }
    print("\n" + json.dumps(record, ensure_ascii=False, sort_keys=True), flush=True)


@pytest.mark.parametrize("case", [TRANSFER_CASE, "M0-SNAPSHOT-01", "M0-SNAPSHOT-02"])
async def test_snapshot_binding(harness, monkeypatch, case):
    config = harness.fixture["cases"][case]
    inputs, expected = config["input"], config["expected"]
    draft = await harness.draft(inputs.get("approveDraftFromCase") or inputs["draftFromCase"])
    context = harness.contexts[inputs["session"]]
    draft_id, key = UUID(draft["draftId"]), str(uuid4())

    stages = {"S0": observe(harness, draft_id)}
    start, start_draft, approved_versions, no_attempt = stages["S0"]
    [approved] = approved_versions
    assert no_attempt is None
    assert start["confirmation_requests"] == start["mandates"] == start["audit"] == 0
    assert all(start[table] == 0 for table in FINANCIAL_TABLES)
    assert approved["version"] == start_draft["current_version"] == 1
    assert approved["contact_id"] == harness.contact_ids["contact-a-an"]
    assert approved["amount_vnd"] == approved["total_vnd"] == 50000 and approved["fee_vnd"] == 0
    assert approved["snapshot_hash"] == digest(approved["snapshot_data"])

    changes = dict(inputs.get("changeAfterApproval", {}))
    contact_alias = changes.pop("recipientContactAlias", "contact-a-an")
    wallet_alias = next(contact["walletAlias"] for contact in harness.fixture["sessions"][inputs["session"]]["contacts"]
                        if contact["alias"] == contact_alias)
    if contact_alias != "contact-a-an":
        changes["contactId"] = str(harness.contact_ids[contact_alias])
    expected_amount = changes.get("amountVnd", approved["amount_vnd"])

    async def after_registration(_session_id, _draft_id, request_id):
        stages["S1"] = observe(harness, draft_id)
        pending, locked_draft, versions, attempt = stages["S1"]
        assert locked_draft == start_draft and versions == approved_versions
        assert pending["requests"] == [["PENDING", None]] and pending["mandateStatuses"] == ["ISSUED"]
        assert attempt["request_id"] == request_id and attempt["draft_version"] == 1
        assert (pending["confirmation_requests"], pending["mandates"], pending["audit"]) == (1, 1, 0)
        assert not any(finance_delta(start, pending)["balances"].values())
        assert all(pending[table] == 0 for table in FINANCIAL_TABLES)

        if changes:
            edited = await harness.service.edit_draft(context, draft_id, {"expectedVersion": 1, **changes})
            assert (edited["version"], edited["amountVnd"], edited["feeVnd"], edited["totalVnd"]) == (
                2, expected_amount, 0, expected_amount,
            )
            assert edited["recipient"]["id"] == str(harness.contact_ids[contact_alias])
            assert edited["draftId"] == draft["draftId"] and edited["createdAt"] == draft["createdAt"]
            assert edited["expiresAt"] == draft["expiresAt"] and edited["status"] == "AWAITING_CONFIRMATION"
            assert edited["confirmationPending"] is False and edited["transactionId"] is None
        stages["S2"] = observe(harness, draft_id)

        if not changes:
            assert stages["S2"] == stages["S1"]
            return

        edited_db, edited_draft, edited_versions, revoked = stages["S2"]
        old, new = edited_versions
        assert old == approved
        assert edited_draft["current_version"] == new["version"] == 2
        assert edited_draft["expires_at"] == start_draft["expires_at"]
        assert new["contact_id"] == harness.contact_ids[contact_alias]
        assert new["destination_wallet_id"] == harness.wallet_ids[wallet_alias]
        assert new["source_wallet_id"] == approved["source_wallet_id"]
        assert (new["amount_vnd"], new["fee_vnd"], new["total_vnd"], new["currency"]) == (
            expected_amount, 0, expected_amount, "VND",
        )
        assert new["snapshot_hash"] == digest(new["snapshot_data"]) and old["snapshot_hash"] != new["snapshot_hash"]
        assert (edited_db["drafts"], edited_db["versions"], edited_db["confirmation_requests"],
                edited_db["mandates"], edited_db["audit"]) == (1, 2, 1, 1, 1)
        assert edited_db["requests"] == [["REJECTED", "SNAPSHOT_CHANGED"]]
        assert edited_db["mandateStatuses"] == ["REVOKED"]
        assert edited_db["auditEvents"] == [["REJECTED", "SNAPSHOT_CHANGED", POLICY_VERSION]]
        assert revoked["request_id"] == request_id and revoked["draft_version"] == 1
        assert revoked["mandate_id"] == attempt["mandate_id"] and revoked["consumed_at"] is None
        assert revoked["audit_linked"] and not revoked["audit_has_transaction"]
        assert edited_db["balances"] == start["balances"]
        assert all(edited_db[table] == 0 for table in FINANCIAL_TABLES)

    monkeypatch.setattr(harness.service, "_after_registration", after_registration)
    result = await asyncio.wait_for(harness.confirm(draft, key, session=inputs["session"]), timeout=10)
    stages["S3"] = observe(harness, draft_id)
    final, final_draft, final_versions, final_attempt = stages["S3"]

    assert result["draftId"] == draft["draftId"] and result["draftVersion"] == 1
    assert await harness.service.lookup(context, key) == result
    delta = finance_delta(start, final)
    assert (delta["transactions"], delta["receipts"]) == (expected["newTransactionCount"], expected["newReceiptCount"])

    if changes:
        assert (result["status"] == "SUCCEEDED") is expected["previousApprovalAccepted"]
        assert result["status"] == "REJECTED" and result["reasonCode"] == "SNAPSHOT_CHANGED"
        assert result["receipt"] is None and result["transactionId"] is None
        assert final_draft["status"] == "AWAITING_CONFIRMATION"
        assert stages["S3"] == stages["S2"]
        assert expected["balancesUnchanged"] and final["balances"] == start["balances"]
        assert delta["ledger_entries"] == expected["newLedgerEntryCount"] and final["ledger"] == []
        assert await harness.confirm(draft, key) == result
        with pytest.raises(TransferError, match="^IDEMPOTENCY_CONFLICT$"):
            await harness.confirm(draft, key, version=2)
    else:
        assert result["status"] == "SUCCEEDED" and result["reasonCode"] is None
        assert final_draft["status"] == "SUCCEEDED" and final_versions == approved_versions
        assert final["requests"] == [["SUCCEEDED", None]] and final["mandateStatuses"] == ["CONSUMED"]
        assert final["auditEvents"] == [["ALLOWED", "TRANSFER_COMMITTED", POLICY_VERSION]]
        assert final_attempt["draft_version"] == 1 and final_attempt["consumed_at"] is not None
        assert final_attempt["audit_linked"] and final_attempt["audit_has_transaction"]
        assert result["receipt"]["transactionId"] == result["transactionId"]
        assert result["receipt"]["draftVersion"] == 1 and result["receipt"]["draftId"] == draft["draftId"]
        for field in ("amountVnd", "feeVnd", "totalVnd", "recipient", "source"):
            assert result["receipt"][field] == draft[field]
        assert final["balances"] == expected["finalBalancesVnd"]
        assert delta["ledger_entries"] == len(expected["ledgerEntries"])
        assert final["ledger"] == [
            ["DEBIT" if entry["deltaVnd"] < 0 else "CREDIT", entry["walletAlias"], abs(entry["deltaVnd"]),
             final["balances"][entry["walletAlias"]]]
            for entry in expected["ledgerEntries"]
        ]
    assert observe(harness, draft_id) == stages["S3"]
    report(harness, case, result, stages)


async def test_no_op_edit_preserves_pending_approval(harness, monkeypatch):
    draft = await harness.draft()
    draft_id = UUID(draft["draftId"])

    async def after_registration(*_):
        before = observe(harness, draft_id)
        edited = await harness.service.edit_draft(harness.contexts["A"], draft_id, {
            "expectedVersion": 1, "amountVnd": draft["amountVnd"], "contactId": draft["recipient"]["id"],
        })
        assert edited["version"] == 1 and edited["confirmationPending"] is True
        assert observe(harness, draft_id) == before

    monkeypatch.setattr(harness.service, "_after_registration", after_registration)
    result = await harness.confirm(draft, str(uuid4()))
    assert result["status"] == "SUCCEEDED" and result["receipt"]["draftVersion"] == 1
    assert harness.snapshot()["versions"] == 1


async def test_edit_rejected_after_t2_commits(harness):
    draft = await harness.draft()
    draft_id, key = UUID(draft["draftId"]), str(uuid4())
    result = await harness.confirm(draft, key)
    assert result["status"] == "SUCCEEDED"
    before = observe(harness, draft_id)
    with pytest.raises(TransferError, match="^DRAFT_ALREADY_SUCCEEDED$"):
        await harness.service.edit_draft(harness.contexts["A"], draft_id, {"expectedVersion": 1, "amountVnd": 60000})
    assert await harness.service.lookup(harness.contexts["A"], key) == result
    assert observe(harness, draft_id) == before


async def test_edit_requires_owned_draft_and_strict_body(harness):
    draft = await harness.draft()
    draft_id = UUID(draft["draftId"])
    before = observe(harness, draft_id)
    for session, body, reason in [
        (None, {"expectedVersion": 1, "amountVnd": 60000}, "AUTH_REQUIRED"),
        ("B", {"expectedVersion": 1, "amountVnd": 60000}, "RESOURCE_NOT_FOUND"),
        ("A", {"expectedVersion": 1, "contactId": str(harness.contact_ids["contact-b-an"])}, "RESOURCE_NOT_FOUND"),
        ("A", {"expectedVersion": 2, "amountVnd": 60000}, "SNAPSHOT_CHANGED"),
        ("A", {"expectedVersion": 1}, "INVALID_REQUEST"),
        ("A", {"expectedVersion": 1, "amountVnd": True}, "INVALID_REQUEST"),
        ("A", {"expectedVersion": 1, "amountVnd": "60000"}, "INVALID_REQUEST"),
        ("A", {"expectedVersion": 1, "amountVnd": None, "contactId": draft["recipient"]["id"]}, "INVALID_REQUEST"),
        ("A", {"expectedVersion": 1, "contactId": "contact-a-binh"}, "INVALID_REQUEST"),
        ("A", {"expectedVersion": 1, "amountVnd": 60000, "feeVnd": 0}, "INVALID_REQUEST"),
        ("A", {"expectedVersion": 1, "amountVnd": 0}, "BUSINESS_VALIDATION_FAILED"),
        ("A", {"expectedVersion": 1, "amountVnd": 5_000_001}, "OVER_LIMIT"),
    ]:
        with pytest.raises(TransferError, match=f"^{reason}$"):
            await harness.service.edit_draft(harness.contexts.get(session), draft_id, body)
    assert observe(harness, draft_id) == before


async def test_v2_requires_separate_confirmation(harness, monkeypatch):
    draft = await harness.draft()
    draft_id = UUID(draft["draftId"])
    edited = None

    async def after_registration(*_):
        nonlocal edited
        edited = await harness.service.edit_draft(harness.contexts["A"], draft_id, {
            "expectedVersion": 1, "amountVnd": 60000, "contactId": str(harness.contact_ids["contact-a-binh"]),
        })

    with monkeypatch.context() as patch:
        patch.setattr(harness.service, "_after_registration", after_registration)
        original = await harness.confirm(draft, str(uuid4()))
    assert original["status"] == "REJECTED" and original["reasonCode"] == "SNAPSHOT_CHANGED"
    before = harness.snapshot()
    assert (before["confirmation_requests"], before["mandates"], before["transactions"]) == (1, 1, 0)
    assert before["mandateStatuses"] == ["REVOKED"]
    assert edited["version"] == 2 and edited["confirmationPending"] is False
    result = await harness.confirm(edited, str(uuid4()), version=2)
    assert result["status"] == "SUCCEEDED" and result["receipt"]["draftVersion"] == 2
    assert result["receipt"]["recipient"] == edited["recipient"] and result["receipt"]["amountVnd"] == 60000
    after = harness.snapshot()
    assert (after["confirmation_requests"], after["mandates"]) == (2, 2)
    assert sorted(after["mandateStatuses"]) == ["CONSUMED", "REVOKED"]
    assert finance_delta(before, after) == {
        "transactions": 1, "ledger_entries": 2, "receipts": 1,
        "balances": {"wallet-a": -60000, "wallet-a-an": 0, "wallet-a-binh": 60000, "wallet-b": 0, "wallet-b-an": 0},
    }
