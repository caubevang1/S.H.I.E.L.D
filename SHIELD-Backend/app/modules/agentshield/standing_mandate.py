"""Standing mandate integrity and scope checks (Tiered Autonomy, BR-31, Doc 10 §10.6.4).

Pure, deterministic functions: no DB, no LLM, no network. The caller (T2 in
``transaction.confirm_service``) loads every input under row locks.
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.modules.agentshield.mandate import canonical_json, format_utc_datetime, sha256_canonical
from app.modules.shared.constants import AUTOPAY_MAX_AMOUNT_VND, POLICY_VERSION

STANDING_MANDATE_SCHEMA_VERSION = 1
_MAC_LABEL = b"shield-standing-mandate-v1"

STANDING_MANDATE_REASON_CODES = frozenset({
    "STANDING_MANDATE_INVALID",
    "STANDING_MANDATE_REVOKED",
    "STANDING_MANDATE_EXPIRED",
    "STANDING_MANDATE_SCOPE_MISMATCH",
    "STANDING_MANDATE_LIMIT_EXCEEDED",
})


def _derived_key(signing_key: str) -> bytes:
    # Domain-separated from per-transaction mandate MACs and signed cursors.
    return hmac.digest(signing_key.encode("utf-8"), _MAC_LABEL, "sha256")


def compute_standing_mandate_fingerprint(
    *, merchant_id: UUID, bill_type: str, max_amount_vnd: int
) -> bytes:
    return sha256_canonical({
        "operation": "PAY_BILL",
        "merchantId": str(merchant_id),
        "billType": bill_type,
        "maxAmountVnd": max_amount_vnd,
    })


def compute_standing_mandate_mac(
    *,
    signing_key: str,
    key_id: str,
    standing_mandate_id: UUID,
    session_id: UUID,
    subject_id: UUID,
    merchant_id: UUID,
    bill_type: str,
    max_amount_vnd: int,
    nonce: UUID,
    created_at: datetime,
    expires_at: datetime,
) -> bytes:
    payload = {
        "schemaVersion": STANDING_MANDATE_SCHEMA_VERSION,
        "keyId": key_id,
        "standingMandateId": str(standing_mandate_id),
        "sessionId": str(session_id),
        "subjectId": str(subject_id),
        "operation": "PAY_BILL",
        "merchantId": str(merchant_id),
        "billType": bill_type,
        "maxAmountVnd": max_amount_vnd,
        "maxExecutionsPerBill": 1,
        "nonce": str(nonce),
        "createdAt": format_utc_datetime(created_at),
        "expiresAt": format_utc_datetime(expires_at),
    }
    return hmac.digest(
        _derived_key(signing_key), canonical_json(payload).encode("utf-8"), "sha256"
    )


def autopay_execution_key_digest(
    *, standing_mandate_id: UUID, draft_id: UUID, draft_version: int
) -> bytes:
    """Deterministic idempotency key for a mandate-authorized execution of one draft version."""
    raw = f"autopay|{standing_mandate_id}|{draft_id}|{draft_version}".encode()
    return hashlib.sha256(raw).digest()


@dataclass(frozen=True, slots=True)
class StandingMandateDecision:
    decision: str  # ALLOW | BLOCK
    reason_code: str
    policy_version: str = POLICY_VERSION


def evaluate_standing_mandate(
    *,
    now: datetime,
    signing_key: str,
    expected_key_id: str,
    session_id: UUID,
    session_subject_id: UUID,
    standing_mandate_id: UUID,
    mandate_session_id: UUID,
    mandate_subject_id: UUID,
    mandate_status: str,
    mandate_operation: str,
    mandate_merchant_id: UUID,
    mandate_bill_type: str,
    mandate_max_amount_vnd: int,
    mandate_key_id: str,
    mandate_nonce: UUID,
    mandate_mac: bytes,
    mandate_payload_schema_version: int,
    mandate_created_at: datetime,
    mandate_expires_at: datetime,
    draft_operation: str,
    draft_merchant_id: UUID | None,
    draft_total_vnd: int,
    merchant_verified: bool | None,
) -> StandingMandateDecision:
    """First-match-wins checks; every failure is a BLOCK (fail closed, never fail open)."""

    def block(code: str) -> StandingMandateDecision:
        return StandingMandateDecision(decision="BLOCK", reason_code=code)

    if mandate_status == "REVOKED":
        return block("STANDING_MANDATE_REVOKED")
    if mandate_status == "EXPIRED" or now >= mandate_expires_at:
        return block("STANDING_MANDATE_EXPIRED")
    if mandate_status != "ACTIVE":
        return block("STANDING_MANDATE_INVALID")
    if (
        mandate_session_id != session_id
        or mandate_subject_id != session_subject_id
        or mandate_key_id != expected_key_id
        or mandate_payload_schema_version != STANDING_MANDATE_SCHEMA_VERSION
    ):
        return block("STANDING_MANDATE_INVALID")
    expected_mac = compute_standing_mandate_mac(
        signing_key=signing_key,
        key_id=mandate_key_id,
        standing_mandate_id=standing_mandate_id,
        session_id=mandate_session_id,
        subject_id=mandate_subject_id,
        merchant_id=mandate_merchant_id,
        bill_type=mandate_bill_type,
        max_amount_vnd=mandate_max_amount_vnd,
        nonce=mandate_nonce,
        created_at=mandate_created_at,
        expires_at=mandate_expires_at,
    )
    if not hmac.compare_digest(expected_mac, mandate_mac):
        return block("STANDING_MANDATE_INVALID")
    if (
        mandate_operation != "PAY_BILL"
        or draft_operation != "PAY_BILL"
        or mandate_bill_type != "ELECTRICITY"
        or draft_merchant_id is None
        or draft_merchant_id != mandate_merchant_id
        or merchant_verified is not True
    ):
        return block("STANDING_MANDATE_SCOPE_MISMATCH")
    if (
        type(draft_total_vnd) is not int
        or draft_total_vnd < 1
        or draft_total_vnd > mandate_max_amount_vnd
        or mandate_max_amount_vnd > AUTOPAY_MAX_AMOUNT_VND
    ):
        return block("STANDING_MANDATE_LIMIT_EXCEEDED")
    return StandingMandateDecision(decision="ALLOW", reason_code="ALLOWED")
