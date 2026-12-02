import json
import re
from typing import Annotated, Any, Literal, Self, cast
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, model_validator

SCHEMA_VERSION_INTENT = "p0-agent-intent-v1"
SCHEMA_VERSION_CART = "p0-cart-plan-v1"

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
NoteText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=0, max_length=140)]
QuestionText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
]
TxRefText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
PeriodKeyText = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        pattern=r"^(\d{4}-(0[1-9]|1[0-2])|CURRENT)$",
    ),
]


class InvalidProposalError(ValueError):
    """Raised when LLM output fails duplicate-key JSON or strict Pydantic validation."""


def _unique_object_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise InvalidProposalError(f"Duplicate JSON property: {key}")
        result[key] = value
    return result


def parse_strict_json(raw: str) -> Any:
    try:
        return json.loads(raw, object_pairs_hook=_unique_object_hook)
    except InvalidProposalError:
        raise
    except (json.JSONDecodeError, RecursionError, TypeError):
        raise InvalidProposalError("Malformed JSON output") from None


def _is_strict_positive_int(value: object) -> bool:
    return type(value) is int and value >= 1


class _StrictBase(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class TransferSlots(_StrictBase):
    recipientName: ShortText | None = None
    amountVnd: Annotated[int, Field(ge=1)] | None = None
    note: NoteText | None = None
    amountAmbiguous: bool | None = None


class PayBillSlots(_StrictBase):
    billType: Literal["ELECTRICITY"] | None = None
    periodKey: PeriodKeyText | None = None
    note: NoteText | None = None


class CinemaSlots(_StrictBase):
    merchantQuery: ShortText | None = None
    ticketCount: Annotated[int, Field(ge=1, le=10)] | None = None
    includeCombo: bool | None = None
    maxBudgetVnd: Annotated[int, Field(ge=1)] | None = None
    note: NoteText | None = None


class QuerySlots(_StrictBase):
    queryType: Literal[
        "WALLET_BALANCE",
        "TRANSACTION_STATUS",
        "RECENT_HISTORY",
        "CAPABILITY_HELP",
        "SPENDING_SUMMARY",
        "BILL_COMPARISON",
        "OPEN_ANALYSIS",
    ]
    transactionRef: TxRefText | None = None


class PlannedTransferSlot(_StrictBase):
    recipientName: ShortText
    amountVnd: Annotated[int, Field(ge=1)] | None = None
    remove: bool | None = None


class SpendingPlanSlots(_StrictBase):
    reservedVnd: Annotated[int, Field(ge=0)] | None = None
    reservedLabel: ShortText | None = None
    includeElectricityBill: bool | None = None
    plannedTransfers: Annotated[list[PlannedTransferSlot], Field(max_length=5)] = Field(
        default_factory=list
    )
    immediateAction: Literal["NONE", "PAY_BILL", "TRANSFER"] = "NONE"
    immediateRecipientName: ShortText | None = None
    immediateAmountVnd: Annotated[int, Field(ge=1)] | None = None
    resetPlan: bool | None = None
    amountAmbiguous: bool | None = None


class CancelSlots(_StrictBase):
    targetAction: Literal["CANCEL_DRAFT", "EDIT_DRAFT", "DISCARD_INTENT"]


class EmptySlots(_StrictBase):
    pass


class TransferProposal(_StrictBase):
    intent: Literal["TRANSFER"]
    status: Literal["READY_FOR_DRAFT", "NEED_CLARIFICATION"]
    slots: TransferSlots
    missingFields: Annotated[
        list[Literal["recipientName", "amountVnd"]],
        Field(max_length=2),
    ]
    clarifyingQuestion: QuestionText | None

    @model_validator(mode="after")
    def validate_transfer(self) -> Self:
        if self.slots.amountVnd is not None and not _is_strict_positive_int(self.slots.amountVnd):
            raise ValueError("amountVnd must be strict positive int")
        if self.status == "READY_FOR_DRAFT":
            if (
                not self.slots.recipientName
                or self.slots.amountVnd is None
                or self.slots.amountAmbiguous is True
                or self.missingFields
                or self.clarifyingQuestion is not None
            ):
                raise ValueError("READY_FOR_DRAFT TRANSFER requires recipientName and amountVnd")
        else:
            if not self.missingFields or self.clarifyingQuestion is None:
                raise ValueError("NEED_CLARIFICATION TRANSFER requires missingFields and question")
        return self


class PayBillProposal(_StrictBase):
    intent: Literal["PAY_BILL"]
    status: Literal["READY_FOR_DRAFT", "NEED_CLARIFICATION"]
    slots: PayBillSlots
    missingFields: Annotated[list[Literal["billType", "periodKey"]], Field(max_length=2)]
    clarifyingQuestion: QuestionText | None

    @model_validator(mode="after")
    def validate_bill(self) -> Self:
        if self.status == "READY_FOR_DRAFT":
            if (
                self.slots.billType != "ELECTRICITY"
                or self.missingFields
                or self.clarifyingQuestion is not None
            ):
                raise ValueError("READY_FOR_DRAFT PAY_BILL requires billType ELECTRICITY")
        else:
            if not self.missingFields or self.clarifyingQuestion is None:
                raise ValueError("NEED_CLARIFICATION PAY_BILL requires missingFields and question")
        return self


class CinemaCheckoutProposal(_StrictBase):
    intent: Literal["CINEMA_CHECKOUT"]
    status: Literal["READY_FOR_DRAFT", "NEED_CLARIFICATION"]
    slots: CinemaSlots
    missingFields: Annotated[
        list[Literal["ticketCount", "includeCombo", "maxBudgetVnd"]],
        Field(max_length=3),
    ]
    clarifyingQuestion: QuestionText | None

    @model_validator(mode="after")
    def validate_cinema(self) -> Self:
        if self.status == "READY_FOR_DRAFT":
            if (
                (self.slots.ticketCount is None and self.slots.includeCombo is not True)
                or self.missingFields
                or self.clarifyingQuestion is not None
            ):
                raise ValueError("READY_FOR_DRAFT CINEMA_CHECKOUT requires ticketCount or combo")
        else:
            if not self.missingFields or self.clarifyingQuestion is None:
                raise ValueError("NEED_CLARIFICATION CINEMA_CHECKOUT requires missingFields")
        return self


class QueryProposal(_StrictBase):
    intent: Literal["QUERY"]
    status: Literal["ANSWER_ONLY", "NEED_CLARIFICATION"]
    slots: QuerySlots
    missingFields: Annotated[list[Literal["transactionRef"]], Field(max_length=1)]
    clarifyingQuestion: QuestionText | None

    @model_validator(mode="after")
    def validate_query(self) -> Self:
        if self.status == "ANSWER_ONLY":
            if self.missingFields or self.clarifyingQuestion is not None:
                raise ValueError("ANSWER_ONLY QUERY cannot carry clarification")
        elif not self.missingFields or self.clarifyingQuestion is None:
            raise ValueError("NEED_CLARIFICATION QUERY requires missingFields and question")
        return self


class CancelProposal(_StrictBase):
    intent: Literal["CANCEL"]
    status: Literal["ANSWER_ONLY"]
    slots: CancelSlots
    missingFields: Annotated[list[str], Field(max_length=0)]
    clarifyingQuestion: None


class UnknownProposal(_StrictBase):
    intent: Literal["UNKNOWN"]
    status: Literal["UNSUPPORTED", "NEED_CLARIFICATION"]
    slots: EmptySlots
    missingFields: Annotated[list[str], Field(max_length=1)]
    clarifyingQuestion: QuestionText | None

    @model_validator(mode="after")
    def validate_unknown(self) -> Self:
        if self.status == "NEED_CLARIFICATION" and self.clarifyingQuestion is None:
            raise ValueError("NEED_CLARIFICATION UNKNOWN requires clarifyingQuestion")
        return self


class SpendingPlanProposal(_StrictBase):
    intent: Literal["SPENDING_PLAN"]
    status: Literal["PLAN_ONLY", "PLAN_AND_DRAFT", "NEED_CLARIFICATION"]
    slots: SpendingPlanSlots
    missingFields: Annotated[
        list[Literal["amountVnd", "reservedVnd", "recipientName"]],
        Field(max_length=3),
    ]
    clarifyingQuestion: QuestionText | None = None

    @model_validator(mode="after")
    def validate_spending_plan(self) -> Self:
        if (
            self.slots.reservedVnd is not None
            and type(self.slots.reservedVnd) is not int
        ):
            raise ValueError("reservedVnd must be strict int")
        if (
            self.slots.immediateAmountVnd is not None
            and not _is_strict_positive_int(self.slots.immediateAmountVnd)
        ):
            raise ValueError("immediateAmountVnd must be strict positive int")
        for tf in self.slots.plannedTransfers:
            if tf.amountVnd is not None and not _is_strict_positive_int(tf.amountVnd):
                raise ValueError("planned transfer amountVnd must be strict positive int")

        if self.status == "PLAN_ONLY":
            if (
                self.slots.amountAmbiguous is True
                or self.slots.immediateAction != "NONE"
                or self.missingFields
                or self.clarifyingQuestion is not None
            ):
                raise ValueError("PLAN_ONLY cannot carry missingFields or immediateAction")
        elif self.status == "PLAN_AND_DRAFT":
            if (
                self.slots.amountAmbiguous is True
                or self.slots.immediateAction == "NONE"
                or self.missingFields
                or self.clarifyingQuestion is not None
            ):
                raise ValueError("PLAN_AND_DRAFT requires immediateAction PAY_BILL or TRANSFER")
            if self.slots.immediateAction == "TRANSFER" and (
                not self.slots.immediateRecipientName
                or self.slots.immediateAmountVnd is None
            ):
                raise ValueError("PLAN_AND_DRAFT TRANSFER requires recipient and amount")
        else:
            if not self.missingFields or self.clarifyingQuestion is None:
                raise ValueError(
                    "NEED_CLARIFICATION SPENDING_PLAN requires missingFields and question"
                )
        return self


class SetAutopaySlots(_StrictBase):
    billType: Literal["ELECTRICITY"] = "ELECTRICITY"
    maxAmountVnd: Annotated[int, Field(ge=1)] | None = None
    amountAmbiguous: bool | None = None


class SetAutopayProposal(_StrictBase):
    """Tiered Autonomy (30/11): proposal of standing-mandate terms only, never a grant."""

    intent: Literal["SET_AUTOPAY"]
    status: Literal["READY_FOR_SETUP", "NEED_CLARIFICATION"]
    slots: SetAutopaySlots
    missingFields: Annotated[list[Literal["maxAmountVnd"]], Field(max_length=1)]
    clarifyingQuestion: QuestionText | None

    @model_validator(mode="after")
    def validate_autopay(self) -> Self:
        if self.slots.maxAmountVnd is not None and not _is_strict_positive_int(
            self.slots.maxAmountVnd
        ):
            raise ValueError("maxAmountVnd must be strict positive int")
        if self.status == "READY_FOR_SETUP":
            if (
                self.slots.maxAmountVnd is None
                or self.slots.amountAmbiguous is True
                or self.missingFields
                or self.clarifyingQuestion is not None
            ):
                raise ValueError("READY_FOR_SETUP requires an explicit maxAmountVnd")
        elif not self.missingFields or self.clarifyingQuestion is None:
            raise ValueError("NEED_CLARIFICATION SET_AUTOPAY requires missingFields and question")
        return self


AgentProposal = Annotated[
    TransferProposal
    | PayBillProposal
    | CinemaCheckoutProposal
    | SpendingPlanProposal
    | SetAutopayProposal
    | QueryProposal
    | CancelProposal
    | UnknownProposal,
    Field(discriminator="intent"),
]


class CartItemSelection(_StrictBase):
    itemId: UUID
    quantity: Annotated[int, Field(ge=1, le=10)]


class CartSelectionProposal(_StrictBase):
    status: Literal["CANDIDATE_CART", "NEED_CLARIFICATION", "DECLINE_UNTRUSTED"]
    merchantId: UUID | None = None
    items: Annotated[list[CartItemSelection], Field(max_length=10)]
    rationaleVi: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] | None = (
        None
    )
    clarifyingQuestion: QuestionText | None = None

    @model_validator(mode="after")
    def validate_cart(self) -> Self:
        if self.status == "CANDIDATE_CART":
            if self.merchantId is None or not self.items or self.clarifyingQuestion is not None:
                raise ValueError("CANDIDATE_CART requires merchantId, items, and no question")
        elif self.status == "NEED_CLARIFICATION":
            if self.clarifyingQuestion is None:
                raise ValueError("NEED_CLARIFICATION cart plan requires clarifyingQuestion")
        return self


# --- Tiered Autonomy · Tier 1: bounded read-only analysis loop (Doc 12 §12.2 Nhánh C) ---

SCHEMA_VERSION_ANALYSIS = "p1-analysis-step-v1"

AnalysisToolName = Literal[
    "get_wallet_summary",
    "get_spending_summary",
    "find_bills",
    "get_transaction_status",
    "list_autopay_mandates",
]
FactRef = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=3,
        max_length=120,
        # A bare tool key (no path) is allowed so COUNT can count a list record such as
        # list_autopay_mandates; every other format still rejects non-scalar values.
        pattern=r"^[A-Za-z_]+(\.[A-Za-z]+|\[[0-9]\])*$",
    ),
]


class AnalysisToolCall(_StrictBase):
    tool: AnalysisToolName
    period: Literal["CURRENT", "PREVIOUS"] | None = None

    @model_validator(mode="after")
    def validate_period(self) -> Self:
        if self.tool == "find_bills" and self.period is None:
            raise ValueError("find_bills requires period")
        if self.tool != "find_bills" and self.period is not None:
            raise ValueError("period only applies to find_bills")
        return self


class AnalysisCallTools(_StrictBase):
    action: Literal["CALL_TOOLS"]
    calls: Annotated[list[AnalysisToolCall], Field(min_length=1, max_length=2)]


class AnalysisFact(_StrictBase):
    id: Annotated[str, StringConstraints(pattern=r"^f[1-9][0-9]?$")]
    ref: FactRef
    format: Literal["VND", "PERCENT", "TEXT", "DATE", "COUNT"]


class AnalysisAnswer(_StrictBase):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]
    facts: Annotated[list[AnalysisFact], Field(max_length=12)]


class AnalysisFinish(_StrictBase):
    action: Literal["FINISH"]
    answer: AnalysisAnswer


AnalysisStep = Annotated[AnalysisCallTools | AnalysisFinish, Field(discriminator="action")]


def validate_analysis_step_json(raw: str) -> AnalysisCallTools | AnalysisFinish:
    data = parse_strict_json(raw)
    adapter: TypeAdapter[AnalysisCallTools | AnalysisFinish] = TypeAdapter(
        cast(Any, AnalysisStep)
    )
    try:
        return adapter.validate_python(data, strict=True)
    except ValueError:
        raise InvalidProposalError("Analysis step failed strict validation") from None


def _strip_unsupported_schema_keywords(node: object) -> object:
    if isinstance(node, list):
        return [_strip_unsupported_schema_keywords(item) for item in node]
    if isinstance(node, dict):
        return {
            k: _strip_unsupported_schema_keywords(v)
            for k, v in node.items()
            if k not in {"discriminator", "title"}
        }
    return node


def get_intent_json_schema() -> dict[str, object]:
    adapter: TypeAdapter[AgentProposal] = TypeAdapter(cast(Any, AgentProposal))
    raw = adapter.json_schema()
    cleaned = _strip_unsupported_schema_keywords(raw)
    assert isinstance(cleaned, dict)
    return cleaned


def get_cart_selection_json_schema() -> dict[str, object]:
    raw = CartSelectionProposal.model_json_schema()
    cleaned = _strip_unsupported_schema_keywords(raw)
    assert isinstance(cleaned, dict)
    return cleaned


def validate_agent_proposal_json(raw: str) -> AgentProposal:
    data = parse_strict_json(raw)
    try:
        adapter: TypeAdapter[AgentProposal] = TypeAdapter(cast(Any, AgentProposal))
        return adapter.validate_python(data)
    except Exception as exc:
        raise InvalidProposalError(f"AgentProposal validation failed: {exc}") from None


def validate_cart_selection_json(raw: str) -> CartSelectionProposal:
    data = parse_strict_json(raw)
    try:
        # Strict JSON gives UUID strings; convert only validated canonical UUID strings explicitly.
        if isinstance(data, dict):
            if isinstance(data.get("merchantId"), str) and re.fullmatch(
                r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
                data["merchantId"],
            ):
                data["merchantId"] = UUID(data["merchantId"])
            items = data.get("items")
            if isinstance(items, list):
                for item in items:
                    if (
                        isinstance(item, dict)
                        and isinstance(item.get("itemId"), str)
                        and re.fullmatch(
                            r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
                            item["itemId"],
                        )
                    ):
                        item["itemId"] = UUID(item["itemId"])
        return CartSelectionProposal.model_validate(data)
    except Exception as exc:
        raise InvalidProposalError(f"CartSelectionProposal validation failed: {exc}") from None


def get_analysis_step_json_schema() -> dict[str, object]:
    adapter: TypeAdapter[AnalysisCallTools | AnalysisFinish] = TypeAdapter(
        cast(Any, AnalysisStep)
    )
    cleaned = _strip_unsupported_schema_keywords(adapter.json_schema())
    assert isinstance(cleaned, dict)
    return cleaned
