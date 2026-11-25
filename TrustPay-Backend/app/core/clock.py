from __future__ import annotations

from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def db_clock(db: AsyncSession) -> datetime:
    """Authoritative server clock from PostgreSQL clock_timestamp()."""
    res: object = (await db.execute(text("SELECT clock_timestamp()"))).scalar_one()
    assert isinstance(res, datetime)
    return res
