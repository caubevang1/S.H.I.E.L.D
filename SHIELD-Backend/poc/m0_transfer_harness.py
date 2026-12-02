"""Disposable PostgreSQL fixture and observations for the transfer PoC."""

import json
import secrets
from dataclasses import dataclass, field
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from argon2 import PasswordHasher
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from check_m0_02 import FIXTURE_PATH, mock_adapter
from m0_contact_graph import build_contact_graph
from m0_contacts import AuthenticatedSession, ContactMatch, FixtureContactRegistry, ReadOnlyContactGateway
from m0_transfer import POLICY_VERSION, TransferService, create_transfer_app
from run_m0_05_postgres import MIGRATOR, REVISION, _engine, checked_test_database

TRANSFER_CASE = "M0-CONFIRM-01"
FINANCIAL_TABLES = ("transactions", "ledger_entries", "receipts")


@dataclass
class Harness:
    owner: Engine
    reader: Engine
    fixture: dict
    service: TransferService
    contexts: dict
    gateway: ReadOnlyContactGateway
    wallet_ids: dict = field(repr=False)
    contact_ids: dict = field(repr=False)
    pin: str = field(repr=False)

    def snapshot(self) -> dict:
        aliases = {id_: alias for alias, id_ in self.wallet_ids.items()}
        # Every snapshot uses a fresh connection in the restricted runtime role.
        with self.reader.connect() as db:
            balances = db.execute(text("SELECT id, balance_vnd FROM wallets")).all()
            counts = db.execute(text("""
                SELECT (SELECT count(*) FROM transaction_drafts) AS drafts,
                       (SELECT count(*) FROM draft_versions) AS versions,
                       (SELECT count(*) FROM confirmation_requests) AS confirmation_requests,
                       (SELECT count(*) FROM mandates) AS mandates,
                       (SELECT count(*) FROM transactions) AS transactions,
                       (SELECT count(*) FROM ledger_entries) AS ledger_entries,
                       (SELECT count(*) FROM receipts) AS receipts,
                       (SELECT count(*) FROM security_events) AS audit
                """)).mappings().one()
            requests = db.execute(text("SELECT status, reason_code FROM confirmation_requests")).all()
            mandates = db.execute(text("SELECT status FROM mandates")).scalars().all()
            audit = db.execute(text("SELECT decision, reason_code, policy_version FROM security_events")).all()
            ledger = db.execute(text("""
                SELECT direction, wallet_id, amount_vnd, balance_after_vnd FROM ledger_entries
                ORDER BY direction DESC
                """)).all()
        return {
            "balances": {aliases[id_]: balance for id_, balance in balances}, **counts,
            "requests": [list(record) for record in requests], "mandateStatuses": mandates,
            "auditEvents": [list(record) for record in audit],
            "ledger": [[direction, aliases[id_], amount, balance] for direction, id_, amount, balance in ledger],
        }

    async def draft(self, case="M0-TEXT-01") -> dict | None:
        turn = self.fixture["cases"][case]["input"]
        context = self.contexts[turn["session"]]
        output = build_contact_graph(mock_adapter, self.gateway).invoke({"text": turn["text"]}, context=context)
        return await self.service.create_from_turn(context, output)

    async def confirm(self, draft, key, *, session="A", version=1, wrong_pin=False):
        pin = self.pin if not wrong_pin else f"{(int(self.pin) + 1) % 1_000_000:06}"
        return await self.service.confirm(self.contexts.get(session), UUID(draft["draftId"]), key,
                                          {"expectedVersion": version, "demoPin": pin})


@pytest.fixture(scope="session")
def database():
    url, version = checked_test_database()
    print(f"PostgreSQL {version} | Alembic {REVISION} | fixture m0-transfer-v1 | {POLICY_VERSION}", flush=True)
    return url


@pytest_asyncio.fixture
async def harness(database):
    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert all(not rows for rows in fixture["initialState"].values())
    owner = _engine(database.set(username=MIGRATOR))
    reader = _engine(database)
    writer = create_async_engine(database, poolclass=NullPool, hide_parameters=True,
                                 connect_args={"connect_timeout": 5, "options": ""})
    pin = f"{secrets.randbelow(1_000_000):06}"
    pin_hash = PasswordHasher().hash(pin)
    contexts, sessions, wallet_ids, contact_ids, registry = {}, {}, {}, {}, {}
    try:
        with owner.begin() as db:
            db.execute(text("""
                TRUNCATE security_events, receipts, ledger_entries, transactions, mandates, confirmation_requests,
                         draft_versions, transaction_drafts, contacts, wallets, pin_attempts, demo_sessions
                RESTART IDENTITY
                """))
            for name, data in fixture["sessions"].items():
                session_id = uuid4()
                contexts[name] = AuthenticatedSession()
                sessions[contexts[name]] = session_id
                registry[name] = []
                db.execute(text("""
                    INSERT INTO demo_sessions (id, subject_id, pin_hash, expires_at)
                    VALUES (:session, :subject, :hash, clock_timestamp() + interval '1 hour')
                    """), dict(session=session_id, subject=uuid4(), hash=pin_hash))
                for wallet in data["wallets"]:
                    wallet_id = wallet_ids[wallet["alias"]] = uuid4()
                    db.execute(text("INSERT INTO wallets VALUES (:session, :id, :kind, :balance, :balance)"),
                               dict(session=session_id, id=wallet_id, kind=wallet["type"], balance=wallet["balanceVnd"]))
                for contact in data["contacts"]:
                    contact_id = contact_ids[contact["alias"]] = uuid4()
                    db.execute(text("""
                        INSERT INTO contacts (session_id, id, wallet_id, display_name)
                        VALUES (:session, :id, :wallet, :name)
                        """), dict(session=session_id, id=contact_id, wallet=wallet_ids[contact["walletAlias"]],
                                   name=contact["displayName"]))
                    registry[name].append(ContactMatch(str(contact_id), contact["displayName"]))
        gateway = ReadOnlyContactGateway(FixtureContactRegistry(registry), {
            context: name for name, context in contexts.items()
        })
        app = create_transfer_app(writer, sessions, secrets.token_bytes(32))
        yield Harness(owner, reader, fixture, app.state.transfer_service, contexts, gateway, wallet_ids, contact_ids, pin)
    finally:
        await writer.dispose()
        reader.dispose()
        owner.dispose()


def evidence(case, code, before, after):
    # Snapshots contain only aliases, balances, counts, statuses, and allowlisted audit fields.
    entry = dict(case=case, code=code, before=before, after=after)
    print("\n" + json.dumps(entry, ensure_ascii=False, sort_keys=True), flush=True)


def assert_no_financial_write(harness, before, after):
    expected = harness.fixture["cases"][TRANSFER_CASE]["expectedWithoutValidConfirmation"]
    assert expected["balancesUnchanged"] and after["balances"] == before["balances"]
    assert [after[table] - before[table] for table in FINANCIAL_TABLES] == [
        expected["newTransactionCount"], expected["newLedgerEntryCount"], expected["newReceiptCount"]
    ]
