from pydantic import BaseModel, ConfigDict


class StrictModel(BaseModel):
    """Base strict DTO: forbids unknown fields and implicit type coercion."""

    model_config = ConfigDict(strict=True, extra="forbid")


class ResponseMeta(StrictModel):
    requestId: str


class ErrorDetailDto(StrictModel):
    field: str
    issue: str


class ErrorBodyDto(StrictModel):
    code: str
    message: str
    details: list[ErrorDetailDto]


class ErrorEnvelopeDto(StrictModel):
    error: ErrorBodyDto
    meta: ResponseMeta
