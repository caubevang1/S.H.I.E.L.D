from dataclasses import dataclass, field
from typing import Literal, Protocol
from uuid import UUID


class LLMProviderPort(Protocol):
    model_id: str
    provider_name: str

    async def generate_structured(
        self,
        *,
        system_prompt: str,
        user_payload: str,
        json_schema: dict[str, object],
        max_output_tokens: int,
        timeout_seconds: float,
    ) -> str: ...


@dataclass(frozen=True, slots=True)
class RedactedTurn:
    role: Literal["USER", "ASSISTANT"]
    content_redacted: str


@dataclass(frozen=True, slots=True)
class ActiveDraftSummary:
    draft_id: UUID
    operation: str
    status: str


@dataclass(frozen=True, slots=True)
class PendingDialogueState:
    schema_version: int
    pending_intent: str | None
    slots: dict[str, object]
    missing_fields: list[str]
    pending_contact_option_ids: list[UUID]
    updated_at: str


@dataclass(frozen=True, slots=True)
class AgentTurnResult:
    outcome: Literal[
        "DRAFT_READY", "NEEDS_CLARIFICATION", "ANSWERED", "DECLINED", "AUTOPAY_SETUP_READY"
    ]
    answer: str
    draft_id: UUID | None = None
    draft_version: int | None = None
    reason_code: str | None = None
    contact_options: list[dict[str, str]] = field(default_factory=list)
    updated_pending_state: PendingDialogueState | None = None
    untrusted_warnings: list[str] = field(default_factory=list)
    spending_plan: dict[str, object] | None = None
    bill_comparison: dict[str, object] | None = None
    tools_called: list[str] = field(default_factory=list)
    provenance_tags: list[str] = field(default_factory=list)
    untrusted_quarantined: bool = False
    autonomy_tier: Literal["FIXED_PIPELINE", "READ_LOOP"] = "FIXED_PIPELINE"
    agent_steps: list[dict[str, object]] = field(default_factory=list)
    autopay_proposal: dict[str, object] | None = None
