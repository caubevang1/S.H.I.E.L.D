import json
from typing import Any

from app.core.errors import SafeErrorDetail, TrustPayError


class DuplicateJsonKeyError(ValueError):
    """Raised when incoming JSON payload contains duplicate keys."""


def unique_object_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise DuplicateJsonKeyError(key)
        result[key] = value
    return result


def loads_strict_json(raw_bytes: bytes) -> Any:
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        raise TrustPayError(
            status_code=400,
            code="INVALID_REQUEST",
            message="Yêu cầu JSON phải mã hóa UTF-8 hợp lệ.",
            details=[SafeErrorDetail(field="body", issue="INVALID_UTF8")],
        ) from None
    try:
        return json.loads(text, object_pairs_hook=unique_object_hook)
    except DuplicateJsonKeyError:
        raise TrustPayError(
            status_code=400,
            code="INVALID_REQUEST",
            message="Yêu cầu không được chứa khóa JSON trùng lặp.",
            details=[SafeErrorDetail(field="body", issue="DUPLICATE_JSON_KEY")],
        ) from None
    except (json.JSONDecodeError, RecursionError):
        raise TrustPayError(
            status_code=400,
            code="INVALID_REQUEST",
            message="Yêu cầu JSON không đúng định dạng.",
            details=[SafeErrorDetail(field="body", issue="MALFORMED_JSON")],
        ) from None
