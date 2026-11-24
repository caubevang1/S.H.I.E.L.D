import json
from collections.abc import Callable
from typing import Annotated, Literal, Self, TypedDict

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

SCHEMA_VERSION = "m0-intent-v1"
SlotName = Literal["recipientName", "amountVnd"]
RecipientName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
ClarifyingQuestion = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class TransferSlots(TypedDict, total=False):
    __pydantic_config__ = ConfigDict(strict=True, extra="forbid")

    recipientName: RecipientName
    amountVnd: Annotated[int, Field(ge=1)]


class IntentProposal(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    intent: Literal["TRANSFER", "PAY_BILL", "CINEMA_CHECKOUT", "QUERY", "CANCEL", "UNKNOWN"]
    status: Literal["READY_FOR_DRAFT", "NEED_CLARIFICATION", "ANSWER_ONLY", "UNSUPPORTED"]
    slots: TransferSlots
    missingFields: Annotated[list[SlotName], Field(max_length=2)]
    clarifyingQuestion: ClarifyingQuestion | None

    @model_validator(mode="after")
    def check_state(self) -> Self:
        missing = {"recipientName", "amountVnd"} - self.slots.keys()
        if self.status == "READY_FOR_DRAFT":
            if self.intent != "TRANSFER" or missing or self.missingFields or self.clarifyingQuestion is not None:
                raise ValueError("A ready transfer requires both slots and no clarification")
        elif self.status == "NEED_CLARIFICATION":
            if (
                self.intent != "TRANSFER"
                or not missing
                or set(self.missingFields) != missing
                or len(self.missingFields) != len(missing)
                or self.clarifyingQuestion is None
            ):
                raise ValueError("A transfer clarification must describe its missing slots")
        return self


class InvalidProposal(ValueError):
    pass


def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise InvalidProposal("Duplicate JSON property")
    return result


def propose_intent(text: str, adapter: Callable[[str], str]) -> IntentProposal:
    raw = adapter(text)
    try:
        return IntentProposal.model_validate(json.loads(raw, object_pairs_hook=unique_object))
    except (ValueError, RecursionError):
        raise InvalidProposal("Invalid intent proposal") from None


def process_turn(
    text: str,
    adapter: Callable[[str], str],
    on_draft_proposal: Callable[[IntentProposal], None],
) -> IntentProposal:
    proposal = propose_intent(text, adapter)
    if proposal.status == "READY_FOR_DRAFT":
        on_draft_proposal(proposal)
    return proposal
