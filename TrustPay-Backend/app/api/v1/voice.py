from __future__ import annotations

import asyncio
import re
from contextlib import nullcontext
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field, ValidationError
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile

from app.core import clock
from app.core.config import Settings
from app.core.errors import SafeErrorDetail, TrustPayError
from app.core.schemas import StrictModel
from app.core.strict_json import loads_strict_json
from app.modules.agentshield.guardian import sanitize_user_text
from app.modules.conversation.models import Message
from app.modules.identity.dependencies import get_db_session, require_session
from app.modules.identity.models import DemoSession
from app.modules.identity.security import AuthenticatedSession, SlidingWindowRateLimiter
from app.modules.shared.constants import STT_SESSION_QUOTA
from app.modules.speech.media import MAX_CLIP_BYTES, measure_webm_opus
from app.modules.speech.ports import SpeechError, STTProviderPort, TTSProviderPort
from app.modules.speech.providers.mock import MockSTTAdapter, MockTTSAdapter
from app.modules.speech.ssml import build_safe_ssml, format_vnd_vi
from app.modules.transaction.models import DraftVersion, Receipt, TransactionDraft

router = APIRouter(prefix="/voice", tags=["Voice"])

_CHUNK_BYTES = 65_536
_MARKDOWN_CLEAN_RE = re.compile(r"[*_`#>]+")


class SpeechRequestDto(StrictModel):
    responseId: Annotated[
        str,
        Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"),
    ]


def _get_stt_adapter(request: Request) -> STTProviderPort:
    adapter = getattr(request.app.state, "stt_adapter", None)
    if adapter is not None:
        return adapter  # type: ignore[no-any-return]
    return MockSTTAdapter()


def _get_tts_adapter(request: Request) -> TTSProviderPort:
    adapter = getattr(request.app.state, "tts_adapter", None)
    if adapter is not None:
        return adapter  # type: ignore[no-any-return]
    return MockTTSAdapter()


def _get_provider_semaphore(request: Request) -> asyncio.Semaphore | None:
    sem = getattr(request.app.state, "provider_semaphore", None)
    return sem if isinstance(sem, asyncio.Semaphore) else None


def _get_tts_rate_limiter(request: Request) -> SlidingWindowRateLimiter | None:
    limiter = getattr(request.app.state, "tts_rate_limiter", None)
    return limiter if isinstance(limiter, SlidingWindowRateLimiter) else None


def _map_speech_error(exc: SpeechError) -> TrustPayError:
    messages = {
        "PAYLOAD_TOO_LARGE": "Tệp âm thanh vượt quá giới hạn 10.000.000 byte.",
        "UNSUPPORTED_MEDIA_TYPE": "Chỉ hỗ trợ định dạng WebM codec Opus (1 luồng audio).",
        "AUDIO_TOO_LONG": "Đoạn ghi âm vượt quá giới hạn tối đa 30 giây.",
        "AUDIO_INVALID": "Dữ liệu âm thanh không hợp lệ hoặc bị hỏng.",
        "API_UNAVAILABLE": "Bộ kiểm tra định dạng âm thanh tạm thời chưa khả dụng.",
    }
    return TrustPayError(
        status_code=exc.status_code,
        code=exc.code,
        message=messages.get(exc.code, "Tệp âm thanh không hợp lệ."),
    )


def _clean_tts_fallback_text(raw: str) -> str:
    cleaned = _MARKDOWN_CLEAN_RE.sub(" ", raw)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > 400:
        cleaned = cleaned[:400].rstrip()
    return cleaned or "Phản hồi từ trợ lý TrustPay."


def _build_draft_speech_text(operation: str, snapshot_data: dict[str, object]) -> str:
    display = snapshot_data.get("display")
    if not isinstance(display, dict):
        return "Bản nháp giao dịch sẵn sàng để bạn kiểm tra trên màn hình."
    recipient = display.get("recipient")
    recipient_name = (
        str(recipient.get("displayName", "đối tác"))
        if isinstance(recipient, dict)
        else "đối tác"
    )
    total_vnd = int(str(display.get("totalVnd", 0)))
    formatted_amount = format_vnd_vi(total_vnd)

    if operation == "TRANSFER":
        return (
            f"Bản nháp chuyển {formatted_amount} đồng cho {recipient_name}, phí 0 đồng. "
            "Vui lòng kiểm tra kỹ trên màn hình trước khi xác nhận bằng mã PIN mô phỏng."
        )
    if operation == "PAY_BILL":
        details = display.get("operationDetails")
        period_key = (
            str(details.get("periodKey", "")) if isinstance(details, dict) else ""
        )
        return (
            f"Bản nháp thanh toán hóa đơn điện kỳ {period_key} của {recipient_name}, "
            f"số tiền {formatted_amount} đồng. "
            "Vui lòng kiểm tra kỹ trên màn hình trước khi xác nhận."
        )
    return (
        f"Bản nháp thanh toán tại {recipient_name} với tổng số tiền {formatted_amount} đồng. "
        "Vui lòng kiểm tra chi tiết giỏ hàng trên màn hình trước khi xác nhận."
    )


def _build_receipt_speech_text(receipt_data: dict[str, object]) -> str:
    recipient = receipt_data.get("recipient")
    recipient_name = (
        str(recipient.get("displayName", "đối tác"))
        if isinstance(recipient, dict)
        else "đối tác"
    )
    total_vnd = int(str(receipt_data.get("totalVnd", 0)))
    formatted_amount = format_vnd_vi(total_vnd)
    operation = str(receipt_data.get("operation", "TRANSFER"))
    if operation == "TRANSFER":
        return f"Giao dịch thành công. Đã chuyển {formatted_amount} đồng tới {recipient_name}."
    return f"Giao dịch thành công. Đã thanh toán {formatted_amount} đồng tới {recipient_name}."


@router.post("/transcriptions", status_code=200)
async def transcribe_voice_endpoint(
    request: Request,
    current_session: Annotated[AuthenticatedSession, Depends(require_session)],
) -> dict[str, object]:
    content_type = (request.headers.get("content-type") or "").split(";", 1)[0].strip().casefold()
    if content_type != "multipart/form-data":
        raise TrustPayError(
            status_code=415,
            code="UNSUPPORTED_MEDIA_TYPE",
            message="Yêu cầu âm thanh phải gửi dưới dạng multipart/form-data.",
        )

    try:
        form = await request.form()
    except Exception:
        raise TrustPayError(
            status_code=400,
            code="INVALID_REQUEST",
            message="Nội dung multipart âm thanh không hợp lệ.",
        ) from None

    items = form.multi_items()
    clip_chunks: list[bytes] = []
    try:
        if len(items) != 1:
            raise TrustPayError(
                status_code=400,
                code="INVALID_REQUEST",
                message="Endpoint chỉ chấp nhận duy nhất một phần tệp tên 'audio'.",
            )
        field_name, field_value = items[0]
        if field_name != "audio" or not isinstance(field_value, UploadFile):
            raise TrustPayError(
                status_code=400,
                code="INVALID_REQUEST",
                message="Endpoint chỉ chấp nhận tệp nhị phân với tên trường 'audio'.",
            )

        part_mime = (field_value.content_type or "").split(";", 1)[0].strip().casefold()
        if part_mime != "audio/webm":
            raise TrustPayError(
                status_code=415,
                code="UNSUPPORTED_MEDIA_TYPE",
                message="Chỉ hỗ trợ tệp âm thanh định dạng audio/webm (codec Opus).",
            )

        total_bytes = 0
        while True:
            chunk = await field_value.read(_CHUNK_BYTES)
            if not chunk:
                break
            total_bytes += len(chunk)
            if total_bytes > MAX_CLIP_BYTES:
                raise TrustPayError(
                    status_code=413,
                    code="PAYLOAD_TOO_LARGE",
                    message="Tệp âm thanh vượt quá giới hạn 10.000.000 byte.",
                )
            clip_chunks.append(chunk)
    finally:
        for _, val in items:
            if isinstance(val, UploadFile):
                await val.close()
        await form.close()

    clip_bytes = b"".join(clip_chunks)
    if not clip_bytes:
        raise TrustPayError(
            status_code=422,
            code="AUDIO_INVALID",
            message="Tệp âm thanh rỗng hoặc không đọc được.",
        )

    # Fail-fast media validation BEFORE consuming atomic STT quota.
    try:
        duration_ms = await measure_webm_opus(clip_bytes)
    except SpeechError as exc:
        raise _map_speech_error(exc) from None

    # Short Tx: verify active session & reserve 1/10 STT quota atomically; release lock before STT.
    session_factory = request.app.state.session_factory
    async with session_factory() as db:
        async with db.begin():
            sess = (
                await db.execute(
                    select(DemoSession)
                    .where(DemoSession.id == current_session.session_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            now = await clock.db_clock(db)
            if sess is None or sess.status != "ACTIVE" or sess.expires_at <= now:
                raise TrustPayError(
                    status_code=401,
                    code="AUTH_REQUIRED",
                    message="Phiên demo không hợp lệ hoặc đã hết hạn.",
                )

            quota_res = await db.execute(
                text(
                    """
                    UPDATE session_usage
                       SET stt_requests = stt_requests + 1,
                           updated_at = :now
                     WHERE session_id = :session_id
                       AND stt_requests < :max_stt
                    RETURNING stt_requests
                    """
                ),
                {
                    "session_id": current_session.session_id,
                    "now": now,
                    "max_stt": STT_SESSION_QUOTA,
                },
            )
            if quota_res.first() is None:
                raise TrustPayError(
                    status_code=429,
                    code="STT_QUOTA_EXHAUSTED",
                    message=(
                        "Bạn đã dùng hết 10 lượt giọng nói trong phiên. Hãy tiếp tục bằng gõ chữ."
                    ),
                )

    settings: Settings = request.app.state.settings
    stt_adapter = _get_stt_adapter(request)
    sem = _get_provider_semaphore(request)
    ctx_mgr = sem if sem is not None else nullcontext()
    async with ctx_mgr:
        raw_transcript = await stt_adapter.transcribe_webm_opus(
            clip_bytes=clip_bytes,
            timeout_seconds=settings.stt_timeout_seconds,
        )

    cleaned_transcript = sanitize_user_text(raw_transcript).strip()[:2000]
    if not cleaned_transcript:
        raise TrustPayError(
            status_code=422,
            code="TRANSCRIPT_EMPTY",
            message="Chưa nghe rõ nội dung, bạn hãy nói lại gần mic hơn hoặc nhập bằng chữ.",
        )

    return {
        "data": {
            "transcript": cleaned_transcript,
            "durationMs": duration_ms,
        },
        "meta": {"requestId": request.state.request_id},
    }


@router.post("/speech")
async def synthesize_speech_endpoint(
    request: Request,
    current_session: Annotated[AuthenticatedSession, Depends(require_session)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    raw_body = await request.body()
    parsed_json = loads_strict_json(raw_body)
    try:
        dto = SpeechRequestDto.model_validate(parsed_json)
    except ValidationError as exc:
        raise TrustPayError(
            status_code=400,
            code="INVALID_REQUEST",
            message="Yêu cầu tổng hợp giọng đọc không hợp lệ.",
            details=[
                SafeErrorDetail(
                    field=".".join(str(p) for p in err.get("loc", ("body",))[-2:])[:120],
                    issue=str(err.get("type", "INVALID_VALUE"))[:120],
                )
                for err in exc.errors()[:5]
            ],
        ) from None

    limiter = _get_tts_rate_limiter(request)
    if limiter is not None:
        allowed, retry_after = limiter.check_and_record(str(current_session.session_id))
        if not allowed:
            raise TrustPayError(
                status_code=429,
                code="RATE_LIMITED",
                message="Bạn thao tác nghe giọng đọc quá nhanh. Vui lòng đợi ít giây rồi thử lại.",
                retry_after=retry_after,
            )

    response_uuid = UUID(dto.responseId)
    msg = (
        await db.execute(
            select(Message).where(
                Message.session_id == current_session.session_id,
                Message.id == response_uuid,
                Message.role == "ASSISTANT",
            )
        )
    ).scalar_one_or_none()
    if msg is None:
        await db.rollback()
        raise TrustPayError(
            status_code=404,
            code="RESOURCE_NOT_FOUND",
            message="Không tìm thấy phản hồi trợ lý trong phiên hiện tại.",
        )

    now = await clock.db_clock(db)
    speech_text: str
    if msg.draft_id is not None and msg.transaction_id is None:
        draft = (
            await db.execute(
                select(TransactionDraft).where(
                    TransactionDraft.session_id == current_session.session_id,
                    TransactionDraft.id == msg.draft_id,
                )
            )
        ).scalar_one_or_none()
        if (
            draft is None
            or draft.status != "AWAITING_CONFIRMATION"
            or draft.current_version != msg.draft_version
            or draft.expires_at <= now
        ):
            await db.rollback()
            raise TrustPayError(
                status_code=409,
                code="SPEECH_SOURCE_STALE",
                message="Bản nháp gắn với phản hồi này đã thay đổi hoặc không còn hiệu lực để đọc.",
            )
        ver_row = (
            await db.execute(
                select(DraftVersion).where(
                    DraftVersion.session_id == current_session.session_id,
                    DraftVersion.draft_id == draft.id,
                    DraftVersion.version == msg.draft_version,
                )
            )
        ).scalar_one_or_none()
        if ver_row is None:
            await db.rollback()
            raise TrustPayError(
                status_code=409,
                code="SPEECH_SOURCE_STALE",
                message="Không tìm thấy phiên bản bản nháp khớp với phản hồi.",
            )
        speech_text = _build_draft_speech_text(draft.operation, ver_row.snapshot_data)
    elif msg.transaction_id is not None:
        receipt = (
            await db.execute(
                select(Receipt).where(
                    Receipt.session_id == current_session.session_id,
                    Receipt.transaction_id == msg.transaction_id,
                )
            )
        ).scalar_one_or_none()
        if receipt is None:
            await db.rollback()
            raise TrustPayError(
                status_code=404,
                code="RESOURCE_NOT_FOUND",
                message="Không tìm thấy biên nhận giao dịch để đọc.",
            )
        speech_text = _build_receipt_speech_text(receipt.display_data)
    else:
        speech_text = _clean_tts_fallback_text(msg.content_redacted)

    await db.rollback()

    settings: Settings = request.app.state.settings
    tts_adapter = _get_tts_adapter(request)
    ssml = build_safe_ssml(speech_text, voice_id=tts_adapter.voice_id)

    sem = _get_provider_semaphore(request)
    ctx_mgr = sem if sem is not None else nullcontext()
    async with ctx_mgr:
        mp3_bytes = await tts_adapter.synthesize_mp3(
            ssml_payload=ssml,
            timeout_seconds=settings.tts_timeout_seconds,
        )

    return Response(
        content=mp3_bytes,
        status_code=200,
        media_type="audio/mpeg",
    )
