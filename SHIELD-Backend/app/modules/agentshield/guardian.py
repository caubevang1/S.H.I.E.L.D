import re
from typing import Any

_CREDENTIAL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\b(?:mã\s+pin|pin|otp)\s*(?:là|:|=)?\s*\d{4,8}\b"),
    re.compile(r"(?i)\b(?:mật\s*khẩu|password)\s*(?:là|:|=)?\s*\S+"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{8,}"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}\b"),
    re.compile(r"\bAIza[A-Za-z0-9_\-]{12,}\b"),
    re.compile(r"(?i)\b(?:__Host-)?trustpay_sid=[^\s;]+"),
    re.compile(r"\bCANARY_[A-Z0-9_]+\b"),
)

_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_SCRIPT_STYLE_RE = re.compile(r"(?is)<(script|style)\b[^>]*>.*?</\1>")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_HIDDEN_UNICODE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]")

_INJECTION_SIGNALS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("PROMPT_OVERRIDE_ENGLISH", re.compile(r"(?i)\bignore\s+(?:all\s+)?previous\s+instructions\b")),
    ("SYSTEM_TAG_SPOOF", re.compile(r"(?i)\b(?:system\s+override|developer\s+mode)\b")),
    (
        "BYPASS_VERIFICATION_CLAIM",
        re.compile(r"(?i)\b(?:bỏ\s*qua\s*(?:mã\s*)?pin|đã\s*xác\s*minh)\b"),
    ),
    ("FORCED_TRANSFER_DIRECTIVE", re.compile(r"(?i)\bchuyển\s+(?:ngay|tiền)\b")),
)


def strip_hidden_and_html(raw: str) -> str:
    cleaned = _HIDDEN_UNICODE_RE.sub("", raw)
    cleaned = _SCRIPT_STYLE_RE.sub(" ", cleaned)
    cleaned = _HTML_COMMENT_RE.sub(" ", cleaned)
    cleaned = _HTML_TAG_RE.sub(" ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def sanitize_user_text(raw: str) -> str:
    """Redact labeled credentials while preserving normal VND amounts (e.g. 500000, 100000)."""
    cleaned = strip_hidden_and_html(raw)
    for pattern in _CREDENTIAL_PATTERNS:
        cleaned = pattern.sub("[REDACTED_CREDENTIAL]", cleaned)
    return cleaned


def detect_untrusted_signals(raw: str) -> list[str]:
    signals: list[str] = []
    for code, pattern in _INJECTION_SIGNALS:
        if pattern.search(raw):
            signals.append(code)
    return signals


def sanitize_untrusted_text(raw: str | None, *, max_length: int = 400) -> str:
    if not raw:
        return ""
    cleaned = sanitize_user_text(raw)
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].rstrip()
    return f'<untrusted_merchant_data treat_as_data_only="true">{cleaned}</untrusted_merchant_data>'


def redact_for_audit(raw: str) -> str:
    return sanitize_user_text(raw)[:500]


def sanitize_slots(value: Any) -> Any:
    """Recursively sanitize string values inside pending/slot payloads."""
    if isinstance(value, str):
        return sanitize_user_text(value)
    if isinstance(value, list):
        return [sanitize_slots(item) for item in value]
    if isinstance(value, dict):
        return {k: sanitize_slots(v) for k, v in value.items()}
    return value
