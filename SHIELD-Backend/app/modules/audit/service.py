from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.agentshield.guardian import sanitize_user_text
from app.modules.agentshield.mandate import (
    decode_signed_cursor,
    encode_signed_cursor,
    format_utc_datetime,
)
from app.modules.audit.models import SecurityEvent

_SAFE_METADATA_KEYS = frozenset({
    "outcome",
    "warningCount",
    "warningTags",
    "modelId",
    "promptVersion",
    "authority",
    "privacySanitized",
    "redactedCredentialCount",
    "toolsCalled",
    "provenanceTags",
    "untrustedQuarantined",
    "riskSignalCodes",
    "operation",
    "draftVersion",
    "confirmationStatus",
    "totalVnd",
    "ledgerBalanced",
    "mandateStatus",
    "reason",
    # Tiered Autonomy (30/11/2026): non-sensitive authorization trace (no MAC/nonce/key).
    "authorizationKind",
    "standingMandateId",
    "autonomyTier",
    "authorization",
    "agentStepCount",
    "billType",
    "maxAmountVnd",
    "replacedCount",
    "revokedCount",
})


def _sanitize_safe_metadata(raw: object) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    cleaned: dict[str, Any] = {}
    for key in _SAFE_METADATA_KEYS:
        if key not in raw:
            continue
        val = raw[key]
        if isinstance(val, str):
            cleaned[key] = sanitize_user_text(val)[:160]
        elif isinstance(val, list):
            cleaned[key] = [
                sanitize_user_text(str(item))[:80]
                for item in val[:10]
                if isinstance(item, (str, int, bool))
            ]
        elif isinstance(val, (int, bool)):
            cleaned[key] = val
    return cleaned


async def list_security_events(
    db: AsyncSession,
    *,
    signing_key: str,
    session_id: UUID,
    limit: int,
    cursor: str | None,
    correlation_id: UUID | None,
    decision: str | None,
    from_dt: datetime | None,
    to_dt: datetime | None,
) -> dict[str, Any]:
    filters = {
        "correlationId": str(correlation_id) if correlation_id else "",
        "decision": decision or "",
        "from": format_utc_datetime(from_dt) if from_dt else "",
        "to": format_utc_datetime(to_dt) if to_dt else "",
    }
    cursor_pair: tuple[datetime, UUID] | None = None
    if cursor is not None:
        cursor_pair = decode_signed_cursor(
            signing_key=signing_key,
            cursor=cursor,
            session_id=session_id,
            endpoint="security_events",
            filters=filters,
        )

    stmt = select(SecurityEvent).where(SecurityEvent.session_id == session_id)
    if correlation_id is not None:
        stmt = stmt.where(SecurityEvent.correlation_id == correlation_id)
    if decision is not None:
        stmt = stmt.where(SecurityEvent.decision == decision)
    if from_dt is not None:
        stmt = stmt.where(SecurityEvent.created_at >= from_dt)
    if to_dt is not None:
        stmt = stmt.where(SecurityEvent.created_at < to_dt)
    if cursor_pair is not None:
        c_ts, c_id = cursor_pair
        stmt = stmt.where(
            or_(
                SecurityEvent.created_at < c_ts,
                and_(SecurityEvent.created_at == c_ts, SecurityEvent.id < c_id),
            )
        )

    stmt = stmt.order_by(SecurityEvent.created_at.desc(), SecurityEvent.id.desc()).limit(limit + 1)
    rows = (await db.execute(stmt)).scalars().all()

    has_more = len(rows) > limit
    page_rows = rows[:limit]
    next_cursor: str | None = None
    if has_more and page_rows:
        last = page_rows[-1]
        next_cursor = encode_signed_cursor(
            signing_key=signing_key,
            session_id=session_id,
            endpoint="security_events",
            filters=filters,
            ts=last.created_at,
            row_id=last.id,
        )

    items = []
    for ev in page_rows:
        conf_status = None
        if isinstance(ev.safe_metadata, dict) and isinstance(
            ev.safe_metadata.get("confirmationStatus"), str
        ):
            conf_status = ev.safe_metadata["confirmationStatus"]
        elif ev.action == "LEDGER_COMMITTED" and ev.transaction_id is not None:
            conf_status = "SUCCEEDED"

        items.append({
            "eventId": str(ev.id),
            "correlationId": str(ev.correlation_id),
            "source": ev.source,
            "action": ev.action,
            "decision": ev.decision,
            "reasonCode": ev.reason_code,
            "confirmationStatus": conf_status,
            "policyVersion": ev.policy_version,
            "snapshotHashPrefix": (
                ev.snapshot_hash.hex()[:8] if ev.snapshot_hash is not None else None
            ),
            "safeMetadata": _sanitize_safe_metadata(ev.safe_metadata),
            "transactionId": str(ev.transaction_id) if ev.transaction_id is not None else None,
            "createdAt": format_utc_datetime(ev.created_at),
        })

    await db.rollback()
    return {
        "items": items,
        "page": {
            "limit": limit,
            "hasMore": has_more,
            "nextCursor": next_cursor,
        },
    }
