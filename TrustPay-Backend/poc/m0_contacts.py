from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated, Literal, Protocol
from unicodedata import normalize

from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError

LookupErrorCode = Literal["AUTH_REQUIRED", "TOOL_NOT_ALLOWED", "INVALID_ARGUMENTS", "INTERNAL_ERROR"]


class AuthenticatedSession:
    """Opaque context registered by the backend during PoC wiring."""

    __slots__ = ()


@dataclass(frozen=True, slots=True)
class ContactMatch:
    contact_id: str
    display_name: str


@dataclass(frozen=True, slots=True)
class ContactLookupResult:
    contacts: tuple[ContactMatch, ...] = ()
    error: LookupErrorCode | None = None


class ContactToolPort(Protocol):
    def call_tool(
        self, context: AuthenticatedSession | None, name: str, args: object
    ) -> ContactLookupResult: ...


class ContactRegistry(Protocol):
    def contacts_for(self, session: str) -> tuple[ContactMatch, ...]: ...


class FixtureContactRegistry:
    def __init__(self, contacts_by_session: Mapping[str, tuple[ContactMatch, ...]]) -> None:
        self._contacts_by_session = dict(contacts_by_session)

    @classmethod
    def from_fixture(cls, fixture: dict) -> "FixtureContactRegistry":
        return cls({
            session: tuple(ContactMatch(row["alias"], row["displayName"]) for row in data["contacts"])
            for session, data in fixture["sessions"].items()
        })

    def contacts_for(self, session: str) -> tuple[ContactMatch, ...]:
        return self._contacts_by_session[session]


class FindContactsArgs(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


def normalized_name(name: str) -> str:
    return normalize("NFC", name).casefold()


class ReadOnlyContactGateway:
    def __init__(self, registry: ContactRegistry, sessions: Mapping[AuthenticatedSession, str]) -> None:
        self._registry = registry
        self._sessions = dict(sessions)

    def call_tool(
        self, context: AuthenticatedSession | None, name: str, args: object
    ) -> ContactLookupResult:
        session = self._sessions.get(context) if type(context) is AuthenticatedSession else None
        if session is None:
            return ContactLookupResult(error="AUTH_REQUIRED")
        if name != "find_contacts":
            return ContactLookupResult(error="TOOL_NOT_ALLOWED")

        if type(args) is not dict:
            return ContactLookupResult(error="INVALID_ARGUMENTS")
        try:
            parsed = FindContactsArgs.model_validate(args)
        except ValidationError:
            return ContactLookupResult(error="INVALID_ARGUMENTS")

        try:
            contacts = self._registry.contacts_for(session)
        except Exception:
            return ContactLookupResult(error="INTERNAL_ERROR")

        query = normalized_name(parsed.query)
        matches = tuple(contact for contact in contacts if normalized_name(contact.display_name) == query)
        return ContactLookupResult(contacts=matches)
