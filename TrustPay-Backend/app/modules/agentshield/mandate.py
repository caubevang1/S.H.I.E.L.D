from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.core.errors import SafeErrorDetail, TrustPayError


def canonical_json(value: dict[str, Any]) -> str:
    """Deterministic UTF-8 canonical JSON representation (Doc 04 §3, Doc 10 §10.6.3)."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_canonical(value: dict[str, Any]) -> bytes:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).digest()


def format_utc_datetime(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_idempotency_key_digest(raw_key: str | None) -> bytes:
    """Validate canonical lowercase UUIDv4 Idempotency-Key and return its 32-byte SHA-256 digest."""
    if not raw_key:
        raise TrustPayError(
            status_code=400,
            code="INVALID_REQUEST",
            message="Thiếu header Idempotency-Key.",
            details=[SafeErrorDetail(field="Idempotency-Key", issue="MISSING_HEADER")],
        )
    try:
        parsed = UUID(raw_key)
    except (ValueError, TypeError, AttributeError):
        raise TrustPayError(
            status_code=400,
            code="INVALID_REQUEST",
            message="Idempotency-Key phải là UUID v4 chuẩn chữ thường.",
            details=[SafeErrorDetail(field="Idempotency-Key", issue="INVALID_UUID_V4")],
        ) from None
    if parsed.version != 4 or str(parsed) != raw_key:
        raise TrustPayError(
            status_code=400,
            code="INVALID_REQUEST",
            message="Idempotency-Key phải là UUID v4 chuẩn chữ thường.",
            details=[SafeErrorDetail(field="Idempotency-Key", issue="INVALID_UUID_V4")],
        )
    return hashlib.sha256(parsed.bytes).digest()


def compute_confirmation_fingerprint(
    *,
    operation: str,
    draft_id: UUID,
    draft_version: int,
    snapshot_hash: bytes,
) -> bytes:
    return sha256_canonical({
        "operation": operation,
        "draftId": str(draft_id),
        "version": draft_version,
        "snapshotHash": snapshot_hash.hex(),
    })


def compute_mandate_mac(
    *,
    signing_key: str,
    key_id: str,
    payload_schema_version: int,
    mandate_id: UUID,
    request_id: UUID,
    subject_id: UUID,
    nonce: UUID,
    issued_at: datetime,
    expires_at: datetime,
    snapshot_hash: bytes,
    snapshot_data: dict[str, Any],
) -> bytes:
    payload = {
        "schemaVersion": payload_schema_version,
        "keyId": key_id,
        "mandateId": str(mandate_id),
        "requestId": str(request_id),
        "subjectId": str(subject_id),
        "nonce": str(nonce),
        "issuedAt": format_utc_datetime(issued_at),
        "expiresAt": format_utc_datetime(expires_at),
        "maxUses": 1,
        "snapshotHash": snapshot_hash.hex(),
        "snapshot": snapshot_data,
    }
    return hmac.digest(
        signing_key.encode("utf-8"),
        canonical_json(payload).encode("utf-8"),
        "sha256",
    )


def verify_mandate_mac(
    *,
    expected_mac: bytes,
    signing_key: str,
    key_id: str,
    payload_schema_version: int,
    mandate_id: UUID,
    request_id: UUID,
    subject_id: UUID,
    nonce: UUID,
    issued_at: datetime,
    expires_at: datetime,
    snapshot_hash: bytes,
    snapshot_data: dict[str, Any],
) -> bool:
    computed = compute_mandate_mac(
        signing_key=signing_key,
        key_id=key_id,
        payload_schema_version=payload_schema_version,
        mandate_id=mandate_id,
        request_id=request_id,
        subject_id=subject_id,
        nonce=nonce,
        issued_at=issued_at,
        expires_at=expires_at,
        snapshot_hash=snapshot_hash,
        snapshot_data=snapshot_data,
    )
    return hmac.compare_digest(expected_mac, computed)


def _cursor_key(signing_key: str) -> bytes:
    return hmac.digest(signing_key.encode("utf-8"), b"trustpay-cursor-key-v1", "sha256")


def encode_signed_cursor(
    *,
    signing_key: str,
    session_id: UUID,
    endpoint: str,
    filters: dict[str, str],
    ts: datetime,
    row_id: UUID,
) -> str:
    payload = {
        "v": 1,
        "sid": str(session_id),
        "ep": endpoint,
        "flt": filters,
        "ts": ts.astimezone(UTC).isoformat(),
        "id": str(row_id),
    }
    raw_bytes = canonical_json(payload).encode("utf-8")
    mac = hmac.digest(_cursor_key(signing_key), raw_bytes, "sha256")[:16]
    envelope = base64.urlsafe_b64encode(raw_bytes).rstrip(b"=").decode("ascii")
    sig = base64.urlsafe_b64encode(mac).rstrip(b"=").decode("ascii")
    token = f"{envelope}.{sig}"
    if len(token) > 1024:
        raise TrustPayError(status_code=500, code="INTERNAL_ERROR", message="Cursor vượt giới hạn.")
    return token


def decode_signed_cursor(
    *,
    signing_key: str,
    cursor: str,
    session_id: UUID,
    endpoint: str,
    filters: dict[str, str],
) -> tuple[datetime, UUID]:
    if not cursor or len(cursor) > 1024 or "." not in cursor:
        raise TrustPayError(
            status_code=400,
            code="INVALID_CURSOR",
            message="Con trỏ phân trang không hợp lệ.",
        )
    try:
        envelope_b64, sig_b64 = cursor.split(".", 1)
        pad_env = "=" * (-len(envelope_b64) % 4)
        pad_sig = "=" * (-len(sig_b64) % 4)
        raw_bytes = base64.urlsafe_b64decode(envelope_b64 + pad_env)
        sig_bytes = base64.urlsafe_b64decode(sig_b64 + pad_sig)
        expected_mac = hmac.digest(_cursor_key(signing_key), raw_bytes, "sha256")[:16]
        if not hmac.compare_digest(sig_bytes, expected_mac):
            raise ValueError("MAC mismatch")
        parsed = json.loads(raw_bytes.decode("utf-8"))
        if (
            not isinstance(parsed, dict)
            or parsed.get("v") != 1
            or parsed.get("sid") != str(session_id)
            or parsed.get("ep") != endpoint
            or parsed.get("flt") != filters
        ):
            raise ValueError("Scope or filter mismatch")
        ts = datetime.fromisoformat(str(parsed["ts"]))
        row_id = UUID(str(parsed["id"]))
        return ts, row_id
    except Exception:
        raise TrustPayError(
            status_code=400,
            code="INVALID_CURSOR",
            message="Con trỏ phân trang không hợp lệ hoặc không khớp bộ lọc.",
        ) from None
