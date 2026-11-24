"""Application service for simulated transfers."""

import asyncio
import hashlib
import hmac
import json
from collections.abc import Mapping
from datetime import timedelta, timezone
from typing import Annotated
from uuid import UUID, uuid4

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from m0_contact_graph import TurnOutput
from m0_contacts import AuthenticatedSession

OPERATION = "TRANSFER"
POLICY_VERSION = "m0-transfer-policy-v1"
MAX_VND = 5_000_000
KEY_ID = "m0-transfer-v1"
MAX_VERSION = 2_147_483_647
ExpectedVersion = Annotated[int, Field(ge=1, le=MAX_VERSION)]


class TransferError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ConfirmationBody(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)

    expectedVersion: ExpectedVersion
    demoPin: SecretStr

    @field_validator("demoPin")
    @classmethod
    def require_six_ascii_digits(cls, value: SecretStr) -> SecretStr:
        pin = value.get_secret_value()
        if len(pin) != 6 or not pin.isascii() or not pin.isdecimal():
            raise ValueError("Expected a six-digit demo PIN")
        return value


class DraftEditBody(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)

    expectedVersion: ExpectedVersion
    amountVnd: int | None = None
    contactId: UUID | None = None

    @field_validator("amountVnd", mode="before")
    @classmethod
    def require_amount(cls, value: object) -> object:
        if value is None:
            raise ValueError("Amount cannot be null")
        return value

    @field_validator("contactId", mode="before")
    @classmethod
    def parse_contact(cls, value: object) -> UUID:
        if not isinstance(value, str):
            raise ValueError("Expected a canonical contact UUID")
        parsed = UUID(value)
        if str(parsed) != value:
            raise ValueError("Expected a canonical contact UUID")
        return parsed


def canonical(value: dict) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest(value: dict) -> bytes:
    return hashlib.sha256(canonical(value).encode("utf-8")).digest()


def key_digest(key: str) -> bytes:
    try:
        parsed = UUID(key)
    except (ValueError, TypeError, AttributeError):
        raise TransferError("INVALID_REQUEST") from None
    if parsed.version != 4 or str(parsed) != key:
        raise TransferError("INVALID_REQUEST")
    return hashlib.sha256(parsed.bytes).digest()


def utc_string(timestamp) -> str:
    return timestamp.astimezone(timezone.utc).isoformat()


def confirmation_fingerprint(draft_id: UUID, version: int, snapshot_hash: bytes) -> bytes:
    return digest({
        "operation": OPERATION, "draftId": str(draft_id), "version": version,
        "snapshotHash": snapshot_hash.hex(),
    })


async def row(db: AsyncConnection, query: str, **params):
    return (await db.execute(text(query), params)).mappings().one_or_none()


async def clock(db: AsyncConnection):
    return await db.scalar(text("SELECT clock_timestamp()"))


def candidate(session_id, draft_id, version, source, contact, amount) -> dict:
    return {
        "schemaVersion": 1, "sessionId": str(session_id), "draftId": str(draft_id),
        "version": version, "operation": OPERATION, "contactVersion": contact["version"],
        "destinationWalletId": str(contact["wallet_id"]),
        "display": {
            "source": {"walletId": str(source), "displayName": "Ví demo"},
            "recipient": {"type": "CONTACT", "id": str(contact["id"]), "displayName": contact["display_name"]},
            "amountVnd": amount, "feeVnd": 0, "totalVnd": amount, "currency": "VND",
        },
    }


def draft_view(snapshot, created_at, expires_at, *, confirmation_pending=False) -> dict:
    return {
        "draftId": snapshot["draftId"], "operation": OPERATION, "status": "AWAITING_CONFIRMATION",
        "version": snapshot["version"], "confirmationPending": confirmation_pending, "transactionId": None,
        "createdAt": utc_string(created_at), "expiresAt": utc_string(expires_at), **snapshot["display"],
    }


def confirmation_result(request, receipt=None) -> dict:
    return {
        "operation": OPERATION, "draftId": str(request["draft_id"]),
        "draftVersion": request["draft_version"], "status": request["status"],
        "reasonCode": request["reason_code"], "transactionId": receipt["transactionId"] if receipt else None,
        "receipt": receipt,
    }


class TransferService:
    def __init__(
        self, engine: AsyncEngine, sessions: Mapping[AuthenticatedSession, UUID], signing_key: bytes
    ) -> None:
        if len(signing_key) < 32:
            raise ValueError("A dedicated mandate signing key of at least 32 bytes is required")
        self._engine = engine
        self._sessions = dict(sessions)
        self._signing_key = signing_key
        self._hasher = PasswordHasher()

    def _session_id(self, context: AuthenticatedSession | None) -> UUID:
        session_id = self._sessions.get(context) if type(context) is AuthenticatedSession else None
        if session_id is None:
            raise TransferError("AUTH_REQUIRED")
        return session_id

    async def _session(self, db, session_id, *, lock: bool = False, require_active: bool = True):
        query = "SELECT * FROM demo_sessions WHERE id = :session_id"
        session = await row(db, query + (" FOR UPDATE" if lock else ""), session_id=session_id)
        if session is None or (require_active and (not session["active"] or session["expires_at"] <= await clock(db))):
            raise TransferError("AUTH_REQUIRED")
        return session

    async def _draft(self, db, session_id, draft_id, *, lock: bool = False):
        query = "SELECT * FROM transaction_drafts WHERE session_id = :session_id AND id = :draft_id"
        draft = await row(db, query + (" FOR UPDATE" if lock else ""), session_id=session_id, draft_id=draft_id)
        if draft is None:
            raise TransferError("RESOURCE_NOT_FOUND")
        return draft

    async def _version(self, db, session_id, draft_id, version):
        return await row(db, """
            SELECT * FROM draft_versions
             WHERE session_id = :session_id AND draft_id = :draft_id AND version = :version
            """, session_id=session_id, draft_id=draft_id, version=version)

    async def _draft_contact(self, db, session_id, contact_id):
        return await row(db, """
            SELECT c.* FROM contacts c JOIN wallets w ON (w.session_id, w.id) = (c.session_id, c.wallet_id)
             WHERE c.session_id = :session_id AND c.id = :contact_id AND c.active AND w.kind = 'PAYEE'
             FOR UPDATE OF c
            """, session_id=session_id, contact_id=contact_id)

    async def _insert_version(self, db, snapshot, now):
        display = snapshot["display"]
        await db.execute(text("""
            INSERT INTO draft_versions (
                session_id, draft_id, version, operation, source_wallet_id, destination_wallet_id,
                contact_id, contact_version, amount_vnd, fee_vnd, total_vnd, currency,
                snapshot_schema_version, snapshot_data, snapshot_hash, created_at
            ) VALUES (
                :session_id, :draft_id, :version, 'TRANSFER', :source, :destination, :contact_id,
                :contact_version, :amount, :fee, :total, :currency, :schema, CAST(:snapshot AS jsonb), :hash, :now
            )
            """), {
                "session_id": UUID(snapshot["sessionId"]), "draft_id": UUID(snapshot["draftId"]),
                "version": snapshot["version"], "schema": snapshot["schemaVersion"],
                "source": UUID(display["source"]["walletId"]), "destination": UUID(snapshot["destinationWalletId"]),
                "contact_id": UUID(display["recipient"]["id"]), "contact_version": snapshot["contactVersion"],
                "amount": display["amountVnd"], "fee": display["feeVnd"], "total": display["totalVnd"],
                "currency": display["currency"], "snapshot": canonical(snapshot), "hash": digest(snapshot), "now": now,
            })

    async def create_from_turn(self, context: AuthenticatedSession | None, turn: TurnOutput) -> dict | None:
        session_id = self._session_id(context)
        proposal, resolution = turn["proposal"], turn.get("resolution")
        if (
            proposal.intent != OPERATION or proposal.status != "READY_FOR_DRAFT"
            or resolution is None or resolution.outcome != "CONTACT_RESOLVED" or resolution.recipient is None
        ):
            return None
        amount = proposal.slots.get("amountVnd")
        if type(amount) is not int or not 1 <= amount <= MAX_VND:
            raise TransferError("OVER_LIMIT")
        try:
            contact_id = UUID(resolution.recipient.contact_id)
        except (ValueError, TypeError, AttributeError):
            raise TransferError("RESOURCE_NOT_FOUND") from None

        draft_id = uuid4()
        async with self._engine.begin() as db:
            await self._session(db, session_id, lock=True)
            contact = await self._draft_contact(db, session_id, contact_id)
            source = await row(db, """
                SELECT id FROM wallets WHERE session_id = :session_id AND kind = 'USER'
                """, session_id=session_id)
            if contact is None or source is None:
                raise TransferError("RESOURCE_NOT_FOUND")
            snapshot = candidate(session_id, draft_id, 1, source["id"], contact, amount)
            now = await clock(db)
            expires = now + timedelta(minutes=10)
            await db.execute(text("""
                INSERT INTO transaction_drafts VALUES
                    (:session_id, :draft_id, 'TRANSFER', 1, 'AWAITING_CONFIRMATION', :now, :expires)
                """), dict(session_id=session_id, draft_id=draft_id, now=now, expires=expires))
            await self._insert_version(db, snapshot, now)
        return {"outcome": "DRAFT_READY", **draft_view(snapshot, now, expires)}

    async def edit_draft(self, context: AuthenticatedSession | None, draft_id: UUID, body: object) -> dict:
        if type(draft_id) is not UUID or not isinstance(body, dict):
            raise TransferError("INVALID_REQUEST")
        try:
            edit = DraftEditBody.model_validate(body)
        except ValidationError:
            raise TransferError("INVALID_REQUEST") from None
        if edit.amountVnd is None and edit.contactId is None:
            raise TransferError("INVALID_REQUEST")
        if edit.amountVnd is not None:
            if edit.amountVnd < 1:
                raise TransferError("BUSINESS_VALIDATION_FAILED")
            if edit.amountVnd > MAX_VND:
                raise TransferError("OVER_LIMIT")

        session_id = self._session_id(context)
        try:
            async with self._engine.begin() as db:
                session = await self._session(db, session_id, lock=True)
                draft = await self._draft(db, session_id, draft_id, lock=True)
                if draft["status"] == "SUCCEEDED":
                    raise TransferError("DRAFT_ALREADY_SUCCEEDED")
                if draft["status"] == "CANCELLED":
                    raise TransferError("DRAFT_CANCELLED")
                current_version = draft["current_version"]
                if edit.expectedVersion != current_version:
                    raise TransferError("SNAPSHOT_CHANGED")
                version = await self._version(db, session_id, draft_id, current_version)
                pending = await row(db, """
                    SELECT id, draft_version FROM confirmation_requests
                     WHERE session_id = :session_id AND draft_id = :draft_id AND status = 'PENDING' FOR UPDATE
                    """, session_id=session_id, draft_id=draft_id)
                mandate = None
                if pending is not None:
                    mandate = await self._locked_mandate(db, session_id, pending["id"])
                    if (mandate is None or mandate["status"] != "ISSUED" or pending["draft_version"] != current_version):
                        raise TransferError("API_UNAVAILABLE")

                contact = await self._draft_contact(db, session_id, edit.contactId or version["contact_id"])
                now = await clock(db)
                if session["expires_at"] <= now:
                    raise TransferError("AUTH_REQUIRED")
                if draft["status"] == "EXPIRED" or draft["expires_at"] <= now:
                    raise TransferError("DRAFT_EXPIRED")
                if contact is None:
                    raise TransferError("RESOURCE_NOT_FOUND")
                amount = version["amount_vnd"] if edit.amountVnd is None else edit.amountVnd
                snapshot = candidate(session_id, draft_id, current_version, version["source_wallet_id"], contact, amount)
                if snapshot == version["snapshot_data"]:
                    return draft_view(snapshot, draft["created_at"], draft["expires_at"],
                                      confirmation_pending=pending is not None)
                if current_version == MAX_VERSION:
                    raise TransferError("BUSINESS_VALIDATION_FAILED")

                snapshot["version"] = current_version + 1
                await self._insert_version(db, snapshot, now)
                await db.execute(text("""
                    UPDATE transaction_drafts SET current_version = :version
                     WHERE session_id = :session_id AND id = :draft_id
                    """), dict(session_id=session_id, draft_id=draft_id, version=snapshot["version"]))
                if pending is not None:
                    await self._finish_pending(db, session_id, pending["id"], mandate["id"], now,
                                               status="REJECTED", reason="SNAPSHOT_CHANGED")
            return draft_view(snapshot, draft["created_at"], draft["expires_at"])
        except SQLAlchemyError:
            raise TransferError("API_UNAVAILABLE") from None

    async def _verify_pin(self, session_id, draft_id, pin: SecretStr):
        async with self._engine.begin() as db:
            session = await self._session(db, session_id, lock=True)
            await self._draft(db, session_id, draft_id)
            now = await clock(db)
            attempts = await row(db, """
                SELECT count(*) AS count FROM pin_attempts
                 WHERE session_id = :session_id AND attempted_at > :cutoff
                """, session_id=session_id, cutoff=now - timedelta(minutes=15))
            if attempts["count"] >= 5:
                raise TransferError("PIN_RATE_LIMITED")
            await db.execute(text("INSERT INTO pin_attempts VALUES (:session_id, :now)"),
                             dict(session_id=session_id, now=now))
        try:
            await asyncio.to_thread(self._hasher.verify, session["pin_hash"], pin.get_secret_value())
        except VerifyMismatchError:
            raise TransferError("DEMO_PIN_INVALID") from None
        except (InvalidHashError, VerificationError):
            raise TransferError("CONFIRMATION_OUTCOME_UNAVAILABLE") from None
        return session

    def _mandate_mac(self, mandate, request, version) -> bytes:
        payload = {
            "schemaVersion": mandate["payload_schema_version"], "keyId": mandate["key_id"],
            "mandateId": str(mandate["id"]), "requestId": str(request["id"]),
            "subjectId": str(mandate["subject_id"]), "nonce": str(mandate["nonce"]),
            "issuedAt": utc_string(mandate["issued_at"]), "expiresAt": utc_string(mandate["expires_at"]),
            "maxUses": 1, "snapshotHash": version["snapshot_hash"].hex(), "snapshot": version["snapshot_data"],
        }
        return hmac.digest(self._signing_key, canonical(payload).encode("utf-8"), "sha256")

    async def _request_by_key(self, db, session_id, hashed_key):
        return await row(db, """
            SELECT * FROM confirmation_requests
             WHERE session_id = :session_id AND operation = 'TRANSFER' AND key_digest = :key_digest
            """, session_id=session_id, key_digest=hashed_key)

    async def _result(self, db, request) -> dict:
        receipt = None
        if request["status"] == "SUCCEEDED":
            record = await row(db, """
                SELECT p.display_data FROM transactions t JOIN receipts p
                  ON (p.session_id, p.transaction_id) = (t.session_id, t.id)
                 WHERE t.session_id = :session_id AND t.request_id = :request_id
                """, session_id=request["session_id"], request_id=request["id"])
            if record is None:
                raise TransferError("CONFIRMATION_OUTCOME_UNAVAILABLE")
            receipt = record["display_data"]
        return confirmation_result(request, receipt)

    async def _register(self, verified, draft_id, expected_version, hashed_key):
        session_id = verified["id"]
        async with self._engine.begin() as db:
            session = await self._session(db, session_id, lock=True)
            if (session["subject_id"], session["pin_hash"]) != (verified["subject_id"], verified["pin_hash"]):
                raise TransferError("AUTH_REQUIRED")
            draft = await self._draft(db, session_id, draft_id, lock=True)
            version = await self._version(db, session_id, draft_id, expected_version)
            fingerprint = confirmation_fingerprint(draft_id, expected_version, version["snapshot_hash"]) if version else None
            existing = await self._request_by_key(db, session_id, hashed_key)
            if existing is not None:
                if fingerprint is None or existing["fingerprint"] != fingerprint:
                    raise TransferError("IDEMPOTENCY_CONFLICT")
                return None, await self._result(db, existing)
            if draft["status"] == "SUCCEEDED":
                raise TransferError("DRAFT_ALREADY_SUCCEEDED")
            if expected_version != draft["current_version"] or version is None:
                raise TransferError("SNAPSHOT_CHANGED")
            now = await clock(db)
            if draft["status"] == "CANCELLED":
                raise TransferError("DRAFT_CANCELLED")
            if draft["status"] == "EXPIRED" or draft["expires_at"] <= now:
                raise TransferError("DRAFT_EXPIRED")
            pending = await row(db, """
                SELECT id FROM confirmation_requests
                 WHERE session_id = :session_id AND draft_id = :draft_id AND status = 'PENDING'
                """, session_id=session_id, draft_id=draft_id)
            if pending is not None:
                raise TransferError("DRAFT_CONFIRMATION_PENDING")
            request_id = uuid4()
            request = dict(id=request_id, session_id=session_id, draft_id=draft_id, draft_version=expected_version,
                           key_digest=hashed_key, fingerprint=fingerprint, now=now)
            await db.execute(text("""
                INSERT INTO confirmation_requests (
                    session_id, id, operation, draft_id, draft_version, key_digest, fingerprint, status, created_at
                ) VALUES (:session_id, :id, 'TRANSFER', :draft_id, :draft_version, :key_digest, :fingerprint, 'PENDING', :now)
                """), request)
            mandate = dict(session_id=session_id, id=uuid4(), request_id=request_id, subject_id=session["subject_id"],
                           nonce=uuid4(), key_id=KEY_ID, payload_schema_version=1, issued_at=now,
                           expires_at=now + timedelta(seconds=120))
            await db.execute(text("""
                INSERT INTO mandates (
                    session_id, id, request_id, subject_id, nonce, key_id, mac,
                    payload_schema_version, issued_at, expires_at, status
                ) VALUES (
                    :session_id, :id, :request_id, :subject_id, :nonce, :key_id, :mac,
                    :payload_schema_version, :issued_at, :expires_at, 'ISSUED'
                )
                """), dict(mandate, mac=self._mandate_mac(mandate, request, version)))
        return request_id, None

    async def _after_registration(self, session_id: UUID, draft_id: UUID, request_id: UUID) -> None:
        """Internal checkpoint after T1 commits and before T2 begins."""

    async def confirm(self, context: AuthenticatedSession | None, draft_id: UUID, key: str, body: object) -> dict:
        try:
            parsed = ConfirmationBody.model_validate(body)
        except ValidationError:
            raise TransferError("INVALID_REQUEST") from None
        if type(draft_id) is not UUID:
            raise TransferError("INVALID_REQUEST")
        hashed_key = key_digest(key)
        session_id = self._session_id(context)
        try:
            verified = await self._verify_pin(session_id, draft_id, parsed.demoPin)
            request_id, replay = await self._register(verified, draft_id, parsed.expectedVersion, hashed_key)
        except SQLAlchemyError:
            raise TransferError("CONFIRMATION_OUTCOME_UNAVAILABLE") from None
        if request_id is None:
            return replay
        await self._after_registration(session_id, draft_id, request_id)

        try:
            return await self._execute_transfer(session_id, draft_id, request_id)
        except TransferError as error:
            return await self._finalize(session_id, draft_id, request_id, error.code)
        except SQLAlchemyError:
            return await self._finalize(session_id, draft_id, request_id, "TRANSACTION_ROLLED_BACK")

    async def lookup(self, context: AuthenticatedSession | None, key: str) -> dict:
        session_id, hashed_key = self._session_id(context), key_digest(key)
        try:
            async with self._engine.connect() as db:
                await self._session(db, session_id)
                request = await self._request_by_key(db, session_id, hashed_key)
                if request is None:
                    raise TransferError("RESOURCE_NOT_FOUND")
                return await self._result(db, request)
        except SQLAlchemyError:
            raise TransferError("CONFIRMATION_OUTCOME_UNAVAILABLE") from None

    async def _locked_mandate(self, db, session_id, request_id):
        return await row(db, """
            SELECT * FROM mandates WHERE session_id = :session_id AND request_id = :request_id FOR UPDATE
            """, session_id=session_id, request_id=request_id)

    async def _lock_attempt(self, db, session_id, draft_id, request_id):
        draft = await self._draft(db, session_id, draft_id, lock=True)
        request = await row(db, """
            SELECT * FROM confirmation_requests WHERE session_id = :session_id AND id = :request_id FOR UPDATE
            """, session_id=session_id, request_id=request_id)
        mandate = await self._locked_mandate(db, session_id, request_id)
        if request is None or mandate is None or request["draft_id"] != draft_id:
            raise TransferError("CONFIRMATION_OUTCOME_UNAVAILABLE")
        return draft, request, mandate

    async def _execute_transfer(self, session_id, draft_id, request_id):
        async with self._engine.begin() as db:
            session = await self._session(db, session_id, lock=True, require_active=False)
            draft, request, mandate = await self._lock_attempt(db, session_id, draft_id, request_id)
            if request["status"] != "PENDING":
                # An edit can finalize this request after T1 commits and before T2 locks the draft.
                return await self._result(db, request)
            if mandate["status"] != "ISSUED":
                raise TransferError("CONFIRMATION_OUTCOME_UNAVAILABLE")
            version = await self._version(db, session_id, draft_id, request["draft_version"])
            contact = await row(db, """
                SELECT * FROM contacts WHERE session_id = :session_id AND id = :contact_id FOR UPDATE
                """, session_id=session_id, contact_id=version["contact_id"])
            source_id, destination_id = version["source_wallet_id"], version["destination_wallet_id"]
            wallets = (await db.execute(text("""
                SELECT * FROM wallets
                 WHERE session_id = :session_id AND id IN (:source, :destination) ORDER BY id FOR UPDATE
                """), dict(session_id=session_id, source=source_id, destination=destination_id))).mappings()
            locked = {wallet["id"]: wallet for wallet in wallets}
            source, destination = locked[source_id], locked[destination_id]
            now = await clock(db)
            if not session["active"] or session["expires_at"] <= now:
                raise TransferError("AUTH_REQUIRED")
            if now >= mandate["expires_at"]:
                raise TransferError("MANDATE_EXPIRED")
            if draft["status"] == "CANCELLED":
                raise TransferError("DRAFT_CANCELLED")
            if draft["status"] != "AWAITING_CONFIRMATION" or draft["current_version"] != version["version"]:
                raise TransferError("SNAPSHOT_CHANGED")
            if (mandate["key_id"] != KEY_ID or mandate["subject_id"] != session["subject_id"]
                or not hmac.compare_digest(mandate["mac"], self._mandate_mac(mandate, request, version))):
                raise TransferError("MANDATE_INVALID")
            if (
                contact is None or not contact["active"] or contact["wallet_id"] != destination_id
                or contact["version"] != version["contact_version"]
                or source["kind"] != "USER" or destination["kind"] != "PAYEE"
            ):
                raise TransferError("SNAPSHOT_CHANGED")
            amount, total = version["amount_vnd"], version["total_vnd"]
            rebuilt = candidate(session_id, draft_id, version["version"], source_id, contact, amount)
            if (rebuilt != version["snapshot_data"] or digest(rebuilt) != version["snapshot_hash"]
                or (version["fee_vnd"], total, version["currency"]) != (0, amount, "VND")):
                raise TransferError("SNAPSHOT_CHANGED")
            if not 1 <= total <= MAX_VND:
                raise TransferError("OVER_LIMIT")
            if source["balance_vnd"] < total:
                raise TransferError("INSUFFICIENT_FUNDS")

            writes = (
                ("DEBIT", source_id, source["balance_vnd"] - total),
                ("CREDIT", destination_id, destination["balance_vnd"] + total),
            )
            for _, wallet_id, balance in writes:
                await db.execute(text("""
                    UPDATE wallets SET balance_vnd = :balance WHERE session_id = :session_id AND id = :wallet_id
                    """), dict(session_id=session_id, wallet_id=wallet_id, balance=balance))
            transaction_id = uuid4()
            params = dict(session_id=session_id, transaction_id=transaction_id, draft_id=draft_id,
                          request_id=request_id, mandate_id=mandate["id"], now=now, **{
                              key: version[key] for key in (
                                  "version", "source_wallet_id", "destination_wallet_id", "amount_vnd",
                                  "fee_vnd", "total_vnd", "currency",
                              )
                          })
            await db.execute(text("""
                INSERT INTO transactions (
                    session_id, id, request_id, mandate_id, draft_id, draft_version, operation,
                    source_wallet_id, destination_wallet_id, amount_vnd, fee_vnd, total_vnd, currency, committed_at
                ) VALUES (
                    :session_id, :transaction_id, :request_id, :mandate_id, :draft_id, :version, 'TRANSFER',
                    :source_wallet_id, :destination_wallet_id, :amount_vnd, :fee_vnd, :total_vnd, :currency, :now
                )
                """), params)
            await db.execute(text("""
                INSERT INTO ledger_entries VALUES
                    (:session_id, :transaction_id, :direction, :wallet_id, :total_vnd, :balance, :now)
                """), [dict(params, direction=direction, wallet_id=wallet_id, balance=balance)
                       for direction, wallet_id, balance in writes])
            receipt = {
                "transactionId": str(transaction_id), "draftId": str(draft_id), "draftVersion": version["version"],
                "operation": OPERATION, "status": "SUCCEEDED", "committedAt": utc_string(now),
                **version["snapshot_data"]["display"],
            }
            await db.execute(text("""
                INSERT INTO receipts VALUES (:session_id, :transaction_id, 1, :now, CAST(:receipt AS jsonb))
                """), dict(params, receipt=canonical(receipt)))
            await db.execute(text("""
                UPDATE transaction_drafts SET status = 'SUCCEEDED' WHERE session_id = :session_id AND id = :draft_id
                """), params)
            await db.execute(text("""
                UPDATE mandates SET status = 'CONSUMED', consumed_at = :now
                 WHERE session_id = :session_id AND id = :mandate_id
                """), params)
            await self._finish_request(db, params, status="SUCCEEDED", decision="ALLOWED", reason=None)
        return confirmation_result(dict(request, status="SUCCEEDED"), receipt)

    async def _finish_request(self, db, params, *, status, decision, reason):
        params = dict(params, status=status, decision=decision, reason=reason, policy=POLICY_VERSION)
        await db.execute(text("""
            UPDATE confirmation_requests SET status = :status, reason_code = :reason, finalized_at = :now
             WHERE session_id = :session_id AND id = :request_id
            """), params)
        await db.execute(text("""
            INSERT INTO security_events (session_id, request_id, transaction_id, decision, reason_code, policy_version, created_at)
            VALUES (:session_id, :request_id, :transaction_id, :decision, coalesce(:reason, 'TRANSFER_COMMITTED'), :policy, :now)
            """), params)

    async def _finish_pending(self, db, session_id, request_id, mandate_id, now, *, status, reason):
        params = dict(session_id=session_id, request_id=request_id, transaction_id=None, mandate_id=mandate_id,
                      now=now, mandate_status="EXPIRED" if status == "EXPIRED" else "REVOKED")
        await db.execute(text("""
            UPDATE mandates SET status = :mandate_status WHERE session_id = :session_id AND id = :mandate_id
            """), params)
        await self._finish_request(db, params, status=status, decision=status, reason=reason)

    async def _finalize(self, session_id, draft_id, request_id, reason):
        try:
            async with self._engine.begin() as db:
                # A fresh primary transaction takes the same locks as T2 before deciding the outcome.
                await self._session(db, session_id, lock=True, require_active=False)
                _, request, mandate = await self._lock_attempt(db, session_id, draft_id, request_id)
                if request["status"] != "PENDING":
                    return await self._result(db, request)
                if reason == "CONFIRMATION_OUTCOME_UNAVAILABLE" or mandate["status"] != "ISSUED":
                    raise TransferError("CONFIRMATION_OUTCOME_UNAVAILABLE")
                status = {
                    "TRANSACTION_ROLLED_BACK": "FAILED", "MANDATE_EXPIRED": "EXPIRED", "DRAFT_CANCELLED": "CANCELLED",
                }.get(reason, "REJECTED")
                await self._finish_pending(db, session_id, request_id, mandate["id"], await clock(db),
                                           status=status, reason=reason)
                return await self._result(db, dict(request, status=status, reason_code=reason))
        except (SQLAlchemyError, TransferError):
            raise TransferError("CONFIRMATION_OUTCOME_UNAVAILABLE") from None


def create_transfer_app(
    engine: AsyncEngine, sessions: Mapping[AuthenticatedSession, UUID], signing_key: bytes
) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.transfer_service = TransferService(engine, sessions, signing_key)
    return app
