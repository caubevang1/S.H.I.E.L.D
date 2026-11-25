from datetime import datetime, time, timedelta, timezone
from math import ceil
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.core.errors import TrustPayError
from app.modules.identity.models import SessionUsage
from app.modules.shared.constants import LLM_SESSION_QUOTA, STT_SESSION_QUOTA

_VIETNAM_TIME = timezone(timedelta(hours=7))


async def reserve_assistant_usage(
    db: AsyncSession,
    *,
    session_id: UUID,
    registered_account: bool,
    kind: Literal["llm", "stt"],
) -> None:
    """Reserve one call in a short transaction before contacting a provider."""
    usage = (
        await db.execute(
            select(SessionUsage).where(SessionUsage.session_id == session_id).with_for_update()
        )
    ).scalar_one_or_none()
    if usage is None:
        raise TrustPayError(
            status_code=503,
            code="API_UNAVAILABLE",
            message="Tạm thời không thể kiểm tra hạn mức trợ lý.",
        )

    now = await clock.db_clock(db)
    local_now = now.astimezone(_VIETNAM_TIME)
    today = local_now.date()
    usage_day = usage.assistant_usage_day
    if registered_account and (usage_day is None or usage_day < today):
        usage.assistant_usage_day = today
        usage.llm_turns = 0
        usage.stt_requests = 0

    if kind == "llm" and usage.llm_turns < LLM_SESSION_QUOTA:
        usage.llm_turns += 1
    elif kind == "stt" and usage.stt_requests < STT_SESSION_QUOTA:
        usage.stt_requests += 1
    else:
        retry_after = None
        period = "trong phiên này"
        if registered_account:
            tomorrow = datetime.combine(today + timedelta(days=1), time.min, _VIETNAM_TIME)
            retry_after = max(1, ceil((tomorrow - local_now).total_seconds()))
            period = "hôm nay. Hạn mức được cấp lại lúc 0 giờ Việt Nam"

        if kind == "llm":
            code = "LLM_QUOTA_EXHAUSTED"
            message = f"Bạn đã dùng hết {LLM_SESSION_QUOTA} lượt trợ lý {period}."
        else:
            code = "STT_QUOTA_EXHAUSTED"
            message = (
                f"Bạn đã dùng hết {STT_SESSION_QUOTA} lượt giọng nói {period}. "
                "Bạn vẫn có thể nhập chữ."
            )

        raise TrustPayError(status_code=429, code=code, message=message, retry_after=retry_after)

    usage.updated_at = now
