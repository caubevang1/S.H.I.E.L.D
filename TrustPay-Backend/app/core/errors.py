from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class SafeErrorDetail:
    field: str
    issue: str


@dataclass(slots=True)
class TrustPayError(Exception):
    """Application error mapped deterministically to API Contracts §4."""

    status_code: int
    code: str
    message: str
    details: list[SafeErrorDetail] = field(default_factory=list)
    retry_after: int | None = None
    confirmation: dict[str, object] | None = None

    def __str__(self) -> str:
        return f"{self.code} ({self.status_code})"
