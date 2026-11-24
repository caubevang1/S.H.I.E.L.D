import hashlib
import secrets
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

# Doc 04 §5.2 & Doc 10 §10.7.1: Argon2id m=19 MiB (19456 KiB), t=2, p=1.
_PIN_HASHER = PasswordHasher(
    time_cost=2,
    memory_cost=19_456,
    parallelism=1,
    hash_len=32,
    salt_len=16,
)


@dataclass(frozen=True, slots=True)
class AuthenticatedSession:
    session_id: UUID
    subject_id: UUID


def generate_session_token() -> tuple[str, bytes]:
    raw_token = secrets.token_urlsafe(32)
    return raw_token, hash_session_token(raw_token)


def hash_session_token(raw_token: str) -> bytes:
    return hashlib.sha256(raw_token.encode("utf-8")).digest()


def hash_demo_pin(pin: str) -> str:
    return _PIN_HASHER.hash(pin)


def verify_demo_pin(pin_hash: str, candidate_pin: str) -> bool:
    try:
        return _PIN_HASHER.verify(pin_hash, candidate_pin)
    except VerifyMismatchError:
        return False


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
