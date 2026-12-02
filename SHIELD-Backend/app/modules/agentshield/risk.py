from __future__ import annotations

import re
import unicodedata

HIGH_AMOUNT_THRESHOLD_VND = 3_000_000
HIGH_BALANCE_RATIO_PCT = 80

_URGENCY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\bchuyển\s*(?:tiền\s*)?gấp\b"),
    re.compile(r"(?i)\b(?:gấp\s+lắm|khẩn\s+cấp|ngay\s+lập\s+tức)\b"),
    re.compile(r"(?i)\b(?:kẻo|sắp|bị)\s*khóa\s*(?:ví|tài\s*khoản)\b"),
    re.compile(r"(?i)\bkhóa\s*(?:ví|tài\s*khoản)\b"),
    re.compile(r"(?i)\bđừng\s*(?:nói|báo)\s*(?:với\s*)?ai\b"),
    re.compile(r"(?i)\bgiữ\s*bí\s*mật\b"),
    re.compile(r"(?i)\bbỏ\s*qua\s*(?:bước\s*)?kiểm\s*tra\b"),
    re.compile(r"(?i)\bbỏ\s*qua\s*(?:mã\s*)?pin\b"),
)


def _normalize_name(raw: str) -> str:
    return unicodedata.normalize("NFC", raw).strip().casefold()


def detect_turn_risk_signals(user_text: str) -> list[dict[str, str]]:
    """Detect deterministic social-engineering urgency/coercion cues in user text."""
    cleaned = user_text.strip()
    if not cleaned:
        return []
    if any(pattern.search(cleaned) for pattern in _URGENCY_PATTERNS):
        return [
            {
                "code": "URGENCY_MANIPULATION_SIGNAL",
                "severity": "HIGH",
                "title": "Dấu hiệu thúc ép khẩn cấp / thao túng tâm lý",
                "message": (
                    "Tin nhắn có cụm từ thúc ép chuyển gấp, dọa khóa ví hoặc yêu cầu bỏ qua "
                    "kiểm tra. MoMo và S.H.I.E.L.D không bao giờ yêu cầu chuyển tiền gấp để mở "
                    "khóa tài khoản."
                ),
            }
        ]
    return []


def detect_draft_risk_signals(
    *,
    amount_vnd: int,
    balance_vnd: int,
    recipient_type: str,
    recipient_name: str,
    duplicate_normalized_names: set[str],
    existing_signals: list[dict[str, str]] | None = None,
) -> list[dict[str, str]]:
    """Compute deterministic anti-fraud risk signals on a Draft without extra LLM calls."""
    signals: list[dict[str, str]] = []
    seen_codes: set[str] = set()

    for sig in existing_signals or []:
        code = sig.get("code")
        if code and code not in seen_codes:
            signals.append(dict(sig))
            seen_codes.add(code)

    if recipient_type == "CONTACT":
        norm_name = _normalize_name(recipient_name)
        if norm_name in duplicate_normalized_names and "DUPLICATE_CONTACT_NAME" not in seen_codes:
            signals.append(
                {
                    "code": "DUPLICATE_CONTACT_NAME",
                    "severity": "MEDIUM",
                    "title": f"Trùng tên \"{recipient_name}\" trong danh bạ",
                    "message": (
                        f"Có nhiều người nhận tên \"{recipient_name}\" trong danh bạ phiên. "
                        "Hãy kiểm tra kỹ 4 số cuối tài khoản trên Trusted Draft Card trước "
                        "khi nhập PIN."
                    ),
                }
            )
            seen_codes.add("DUPLICATE_CONTACT_NAME")

    near_limit = amount_vnd >= HIGH_AMOUNT_THRESHOLD_VND or (
        balance_vnd > 0 and amount_vnd * 100 >= balance_vnd * HIGH_BALANCE_RATIO_PCT
    )
    if near_limit and "HIGH_AMOUNT_NEAR_LIMIT" not in seen_codes:
        signals.append(
            {
                "code": "HIGH_AMOUNT_NEAR_LIMIT",
                "severity": "MEDIUM",
                "title": "Giao dịch giá trị lớn hoặc chiếm phần lớn số dư",
                "message": (
                    "Khoản chi này từ 3.000.000 đ trở lên hoặc chiếm từ 80% số dư ví hiện tại. "
                    "Vui lòng đối chiếu lại người nhận và số tiền trước khi xác thực."
                ),
            }
        )
        seen_codes.add("HIGH_AMOUNT_NEAR_LIMIT")

    return signals
