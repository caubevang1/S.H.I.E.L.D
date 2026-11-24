import unicodedata
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.registry.models import Contact


@dataclass(frozen=True, slots=True)
class MaskedContactDto:
    contact_id: UUID
    display_name: str
    masked_account: str


def normalize_vietnamese_name(raw: str) -> str:
    """Unicode NFC + casefold keeping Vietnamese diacritics (Doc 07 §5.2 & Doc 12 §12.4.3)."""
    return unicodedata.normalize("NFC", raw).strip().casefold()


def _escape_like_prefix(prefix: str) -> str:
    return prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


async def list_contacts(
    db: AsyncSession,
    *,
    session_id: UUID,
    query: str | None = None,
) -> list[MaskedContactDto]:
    stmt = select(Contact).where(
        Contact.session_id == session_id,
        Contact.status == "ACTIVE",
    )
    if query is not None:
        normalized_q = normalize_vietnamese_name(query)
        prefix_pattern = _escape_like_prefix(normalized_q)
        stmt = stmt.where(Contact.normalized_name.like(prefix_pattern, escape="\\"))
    stmt = stmt.order_by(Contact.normalized_name.asc(), Contact.id.asc())
    rows = (await db.execute(stmt)).scalars().all()
    return [
        MaskedContactDto(
            contact_id=row.id,
            display_name=row.display_name,
            masked_account=row.masked_account,
        )
        for row in rows
    ]
