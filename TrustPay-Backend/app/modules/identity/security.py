import hashlib
import secrets
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

# Doc 04 §5.2 & Doc 10 §10.7.1: Argon2id m=19 MiB (19456 KiB), t=2, p=1.
_ARGON2_HASHER = PasswordHasher(
    time_cost=2,
    memory_cost=19_456,
    parallelism=1,
    hash_len=32,
    salt_len=16,
)
_DUMMY_ARGON2_HASH = _ARGON2_HASHER.hash("trustpay-dummy-timing-shield-2026")


@dataclass(frozen=True, slots=True)
class AuthenticatedSession:
    session_id: UUID
    subject_id: UUID
    user_id: UUID | None = None
    auth_session_id: UUID | None = None
    email: str | None = None
    display_name: str | None = None


def generate_session_token() -> tuple[str, bytes]:
    raw_token = secrets.token_urlsafe(32)
    return raw_token, hash_session_token(raw_token)


def hash_session_token(raw_token: str) -> bytes:
    return hashlib.sha256(raw_token.encode("utf-8")).digest()


def hash_secret(raw_secret: str) -> str:
    return _ARGON2_HASHER.hash(raw_secret)


def verify_secret(secret_hash: str, candidate: str) -> bool:
    try:
        return _ARGON2_HASHER.verify(secret_hash, candidate)
    except VerifyMismatchError:
        return False


def dummy_verify_secret(candidate: str) -> None:
    """Constant-time Argon2id work when email is not found to avoid timing oracle."""
    verify_secret(_DUMMY_ARGON2_HASH, candidate)


def hash_demo_pin(pin: str) -> str:
    return hash_secret(pin)


def verify_demo_pin(pin_hash: str, candidate_pin: str) -> bool:
    return verify_secret(pin_hash, candidate_pin)


class SlidingWindowRateLimiter:
    """In-memory single-worker rate limiter (Doc 06 §06.7: 10 req/10 min/IP)."""

    def __init__(self, max_requests: int, window_seconds: int) -> None:
        self._max_requests = max_requests
        self._window_seconds = window_seconds
        self._buckets: dict[str, deque[float]] = defaultdict(deque)

    def check_and_record(self, key: str) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - self._window_seconds
        bucket = self._buckets[key]
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= self._max_requests:
            retry_after = max(1, int(bucket[0] + self._window_seconds - now) + 1)
            return False, retry_after
        bucket.append(now)
        return True, 0
