from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from app.modules.agentshield.mandate import sha256_canonical, verify_mandate_mac
from app.modules.shared.constants import CURRENCY_VND, FEE_VND, MAX_TRANSFER_VND, POLICY_VERSION


@dataclass(frozen=True, slots=True)
class PolicyDecisionResult:
    decision: Literal["ALLOW", "BLOCK", "REVIEW"]
    reason_code: str
    policy_version: str = POLICY_VERSION


def evaluate_transfer_policy(
    *,
    now: datetime,
    session_status: str,
    session_expires_at: datetime,
    session_subject_id: UUID,
    draft_status: str,
    draft_current_version: int,
    version_number: int,
    version_operation: str,
    version_amount_vnd: int,
    version_fee_vnd: int,
    version_total_vnd: int,
    version_currency: str,
    version_snapshot_data: dict[str, Any],
    version_snapshot_hash: bytes,
    rebuilt_snapshot: dict[str, Any],
    mandate_id: UUID,
    request_id: UUID,
    mandate_status: str,
    mandate_key_id: str,
    expected_key_id: str,
    mandate_subject_id: UUID,
    mandate_nonce: UUID,
    mandate_issued_at: datetime,
    mandate_expires_at: datetime,
    mandate_mac: bytes,
    signing_key: str,
    contact_exists: bool,
    contact_status: str | None,
    contact_version: int | None,
    version_contact_version: int | None,
    contact_target_wallet_id: UUID | None,
    source_wallet_id: UUID,
    source_wallet_kind: str,
    source_wallet_status: str,
    source_wallet_balance_vnd: int,
    dest_wallet_id: UUID,
    dest_wallet_kind: str,
    dest_wallet_status: str,
) -> PolicyDecisionResult:
    """Pure deterministic AgentShield final control before T2 ledger write (Doc 10 §10.6.3)."""
    if session_status != "ACTIVE" or now >= session_expires_at:
        return PolicyDecisionResult(decision="BLOCK", reason_code="AUTH_REQUIRED")

    if mandate_status == "CONSUMED":
        return PolicyDecisionResult(decision="BLOCK", reason_code="MANDATE_CONSUMED")

    if mandate_status == "EXPIRED":
        return PolicyDecisionResult(decision="BLOCK", reason_code="MANDATE_EXPIRED")

    if mandate_status != "ISSUED":
        return PolicyDecisionResult(decision="BLOCK", reason_code="MANDATE_INVALID")

    if now >= mandate_expires_at:
        return PolicyDecisionResult(decision="BLOCK", reason_code="MANDATE_EXPIRED")

    if draft_status == "CANCELLED":
        return PolicyDecisionResult(decision="BLOCK", reason_code="DRAFT_CANCELLED")

    if draft_status != "AWAITING_CONFIRMATION" or draft_current_version != version_number:
        return PolicyDecisionResult(decision="BLOCK", reason_code="SNAPSHOT_CHANGED")

    if mandate_key_id != expected_key_id or mandate_subject_id != session_subject_id:
        return PolicyDecisionResult(decision="BLOCK", reason_code="MANDATE_INVALID")

    mac_valid = verify_mandate_mac(
        expected_mac=mandate_mac,
        signing_key=signing_key,
        key_id=mandate_key_id,
        payload_schema_version=1,
        mandate_id=mandate_id,
        request_id=request_id,
        subject_id=mandate_subject_id,
        nonce=mandate_nonce,
        issued_at=mandate_issued_at,
        expires_at=mandate_expires_at,
        snapshot_hash=version_snapshot_hash,
        snapshot_data=version_snapshot_data,
    )
    if not mac_valid:
        return PolicyDecisionResult(decision="BLOCK", reason_code="MANDATE_INVALID")

    if (
        not contact_exists
        or contact_status != "ACTIVE"
        or contact_target_wallet_id != dest_wallet_id
        or source_wallet_id == dest_wallet_id
        or source_wallet_kind != "USER"
        or source_wallet_status != "ACTIVE"
        or dest_wallet_kind != "PAYEE"
        or dest_wallet_status != "ACTIVE"
    ):
        return PolicyDecisionResult(decision="BLOCK", reason_code="PAYEE_NOT_ALLOWED")

    if (
        contact_version != version_contact_version
        or rebuilt_snapshot != version_snapshot_data
        or sha256_canonical(rebuilt_snapshot) != version_snapshot_hash
    ):
        return PolicyDecisionResult(decision="BLOCK", reason_code="SNAPSHOT_CHANGED")

    if (
        version_operation != "TRANSFER"
        or version_fee_vnd != FEE_VND
        or version_currency != CURRENCY_VND
        or version_total_vnd != version_amount_vnd + version_fee_vnd
        or version_total_vnd < 1
        or version_total_vnd > MAX_TRANSFER_VND
    ):
        return PolicyDecisionResult(decision="BLOCK", reason_code="OVER_LIMIT")

    if source_wallet_balance_vnd < version_total_vnd:
        return PolicyDecisionResult(decision="BLOCK", reason_code="INSUFFICIENT_FUNDS")

    return PolicyDecisionResult(decision="ALLOW", reason_code="ALLOWED")
