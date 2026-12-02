from dataclasses import dataclass
from typing import Literal, Protocol
from uuid import UUID


@dataclass(frozen=True, slots=True)
class AuthenticatedContext:
    """Server-derived context passed into ToolGateway (never serialized into LLM prompt)."""

    session_id: UUID
    subject_id: UUID
    conversation_id: UUID
    correlation_id: UUID
    request_deadline_monotonic: float


class ToolGatewayPort(Protocol):
    """Closed 10-tool allowlist (Doc 12 §12.5.1). Zero approve/sign/execute/pin/sql tools."""

    async def find_contacts(
        self, context: AuthenticatedContext, *, query: str
    ) -> list[dict[str, str]]: ...

    async def get_wallet_summary(self, context: AuthenticatedContext) -> dict[str, object]: ...

    async def find_bills(
        self, context: AuthenticatedContext, *, bill_type: Literal["ELECTRICITY"], period_key: str
    ) -> list[dict[str, object]]: ...

    async def list_merchants(
        self, context: AuthenticatedContext, *, category: Literal["CINEMA", "UTILITY"]
    ) -> list[dict[str, object]]: ...

    async def get_catalog(
        self, context: AuthenticatedContext, *, merchant_id: UUID
    ) -> dict[str, object]: ...

    async def quote_cart(
        self,
        context: AuthenticatedContext,
        *,
        merchant_id: UUID,
        items: list[dict[str, object]],
    ) -> dict[str, object]: ...

    async def propose_draft(
        self,
        context: AuthenticatedContext,
        *,
        operation: Literal["TRANSFER", "PAY_BILL", "CINEMA_CHECKOUT"],
        payload: dict[str, object],
    ) -> dict[str, object]: ...

    async def get_transaction_status(
        self, context: AuthenticatedContext, *, transaction_id: UUID | None = None
    ) -> dict[str, object] | None: ...

    async def get_spending_summary(
        self, context: AuthenticatedContext
    ) -> dict[str, object]: ...

    async def list_autopay_mandates(
        self, context: AuthenticatedContext
    ) -> list[dict[str, object]]: ...
