from __future__ import annotations

import subprocess
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from app.core.config import Settings
from app.main import create_app
from app.modules.speech.ssml import VIETNAMESE_VOICE
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from tests.integration.financial_oracle import SteppableDbClock
from tests.integration.pg_harness import disposable_pg16_database, session_row_for_client

ORIGIN = "https://localhost"


def _csrf() -> dict[str, str]:
    return {"Origin": ORIGIN, "X-Shield-Request": "web"}


def _settings(db_url: str) -> Settings:
    return Settings(
        environment="test",
        database_url=db_url,
        allowed_origins_raw=ORIGIN,
        cookie_secure=True,
        expose_openapi=False,
        enable_internal_readyz=True,
        expected_alembic_revision="0006_standing_mandates",
        public_confirm_enabled=True,
        seed_profile="STANDARD_10M",
        mandate_hmac_key="m4-vt04-voice-hmac-key-at-least-32-bytes!",
        session_rate_limit_max=100,
        tts_rate_limit_max=6,
    )


def _gen_audio(tmp_path: Path, filename: str, *, duration_s: float, args: list[str]) -> bytes:
    out = tmp_path / filename
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={duration_s}",
            *args,
            str(out),
        ],
        check=True,
        capture_output=True,
    )
    return out.read_bytes()


def _gen_two_stream_webm(tmp_path: Path, filename: str) -> bytes:
    out = tmp_path / filename
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=64x64:d=1.0",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1.0",
            "-c:v",
            "libvpx",
            "-c:a",
            "libopus",
            "-f",
            "webm",
            str(out),
        ],
        check=True,
        capture_output=True,
    )
    return out.read_bytes()


async def test_vt04_stt_media_validation_zero_temp_files_and_atomic_quota(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """VT-04 STT: fail-fast EBML/ffprobe, 0 temp files, 0 quota charge on reject, 10/session cap."""
    isolated_tmp = tmp_path / "speech_tmp"
    isolated_tmp.mkdir()
    monkeypatch.setenv("TMPDIR", str(isolated_tmp))

    valid_webm = _gen_audio(
        tmp_path, "valid.webm", duration_s=1.5, args=["-c:a", "libopus", "-f", "webm"]
    )
    mkv_fake = _gen_audio(
        tmp_path, "fake.mkv", duration_s=1.0, args=["-c:a", "libopus", "-f", "matroska"]
    )
    vorbis_webm = _gen_audio(
        tmp_path,
        "vorbis.webm",
        duration_s=1.0,
        args=["-ac", "2", "-ar", "48000", "-c:a", "vorbis", "-strict", "-2", "-f", "webm"],
    )
    two_stream_webm = _gen_two_stream_webm(tmp_path, "two.webm")
    too_long_webm = _gen_audio(
        tmp_path,
        "too_long.webm",
        duration_s=31.0,
        args=["-c:a", "libopus", "-b:a", "12k", "-f", "webm"],
    )

    with disposable_pg16_database() as pg_env:
        app = create_app(_settings(pg_env.runtime_async_url), use_null_pool=True)
        migrator_engine = create_engine(pg_env.migrator_sync_url, poolclass=NullPool)
        try:
            async with app.router.lifespan_context(app):
                transport = ASGITransport(app=app)
                async with AsyncClient(transport=transport, base_url=ORIGIN) as client:
                    assert (
                        await client.post("/api/v1/demo/sessions", headers=_csrf())
                    ).status_code == 201
                    conv_id = (
                        await client.post("/api/v1/conversations", headers=_csrf())
                    ).json()["data"]["conversationId"]

                    # 1. Rejected clips must NOT deduct STT quota or leave temp files
                    r_json = await client.post(
                        "/api/v1/voice/transcriptions",
                        headers=_csrf(),
                        json={"url": "https://evil.example/a.webm"},
                    )
                    assert r_json.status_code == 415

                    r_extra = await client.post(
                        "/api/v1/voice/transcriptions",
                        headers=_csrf(),
                        files={"audio": ("clip.webm", valid_webm, "audio/webm")},
                        data={"duration": "1500"},
                    )
                    assert r_extra.status_code == 400
                    assert r_extra.json()["error"]["code"] == "INVALID_REQUEST"

                    r_mime = await client.post(
                        "/api/v1/voice/transcriptions",
                        headers=_csrf(),
                        files={"audio": ("clip.mp3", valid_webm, "audio/mpeg")},
                    )
                    assert r_mime.status_code == 415

                    big_blob = b"\x1a\x45\xdf\xa3" + b"0" * 10_000_100
                    r_big = await client.post(
                        "/api/v1/voice/transcriptions",
                        headers=_csrf(),
                        files={"audio": ("big.webm", big_blob, "audio/webm")},
                    )
                    assert r_big.status_code == 413

                    r_mkv = await client.post(
                        "/api/v1/voice/transcriptions",
                        headers=_csrf(),
                        files={"audio": ("fake.webm", mkv_fake, "audio/webm")},
                    )
                    assert r_mkv.status_code == 422
                    assert r_mkv.json()["error"]["code"] == "AUDIO_INVALID"

                    r_vorbis = await client.post(
                        "/api/v1/voice/transcriptions",
                        headers=_csrf(),
                        files={"audio": ("v.webm", vorbis_webm, "audio/webm")},
                    )
                    assert r_vorbis.status_code == 415
                    assert r_vorbis.json()["error"]["code"] == "UNSUPPORTED_MEDIA_TYPE"

                    r_two = await client.post(
                        "/api/v1/voice/transcriptions",
                        headers=_csrf(),
                        files={"audio": ("two.webm", two_stream_webm, "audio/webm")},
                    )
                    assert r_two.status_code == 415

                    r_long = await client.post(
                        "/api/v1/voice/transcriptions",
                        headers=_csrf(),
                        files={"audio": ("long.webm", too_long_webm, "audio/webm")},
                    )
                    assert r_long.status_code == 422
                    assert r_long.json()["error"]["code"] == "AUDIO_TOO_LONG"

                    assert list(isolated_tmp.iterdir()) == []
                    own_sid = session_row_for_client(migrator_engine, client)[0]
                    with migrator_engine.connect() as mconn:
                        used_after_bad: int = int(
                            mconn.execute(
                                text(
                                    "SELECT stt_requests FROM session_usage "
                                    "WHERE session_id = :sid"
                                ),
                                {"sid": own_sid},
                            ).scalar_one()
                        )
                        assert used_after_bad == 0

                    # 2. Empty transcript from STT -> 422 TRANSCRIPT_EMPTY (1 quota used)
                    class _EmptySTT:
                        model_id = "mock-empty"
                        provider_name = "mock"

                        async def transcribe_webm_opus(
                            self, *, clip_bytes: bytes, timeout_seconds: float
                        ) -> str:
                            return "   "

                    orig_stt = app.state.stt_adapter
                    app.state.stt_adapter = _EmptySTT()
                    r_empty_tr = await client.post(
                        "/api/v1/voice/transcriptions",
                        headers=_csrf(),
                        files={"audio": ("ok.webm", valid_webm, "audio/webm;codecs=opus")},
                    )
                    assert r_empty_tr.status_code == 422
                    assert r_empty_tr.json()["error"]["code"] == "TRANSCRIPT_EMPTY"
                    app.state.stt_adapter = orig_stt

                    # 3. Remaining 9 valid STT calls succeed (total 10/10); 11th -> 429; text works
                    for _ in range(9):
                        r_ok = await client.post(
                            "/api/v1/voice/transcriptions",
                            headers=_csrf(),
                            files={"audio": ("ok.webm", valid_webm, "audio/webm;codecs=opus")},
                        )
                        assert r_ok.status_code == 200
                        body = r_ok.json()["data"]
                        assert body["transcript"] == "Chuyển cho mẹ 500 nghìn"
                        assert 1000 <= body["durationMs"] <= 2000

                    r_11 = await client.post(
                        "/api/v1/voice/transcriptions",
                        headers=_csrf(),
                        files={"audio": ("ok.webm", valid_webm, "audio/webm")},
                    )
                    assert r_11.status_code == 429
                    assert r_11.json()["error"]["code"] == "STT_QUOTA_EXHAUSTED"

                    r_chat = await client.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf(),
                        json={"text": "Chuyển cho mẹ 500 nghìn"},
                    )
                    assert r_chat.status_code == 200
                    assert r_chat.json()["data"]["outcome"] == "DRAFT_READY"
                    assert list(isolated_tmp.iterdir()) == []
        finally:
            migrator_engine.dispose()


async def test_vt04_tts_ownership_stale_ssml_and_rate_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """VT-04 TTS: 200 audio/mpeg + VND + SSML escape, 404 BOLA, 409 stale, 429 6/min."""
    with disposable_pg16_database() as pg_env:
        app = create_app(_settings(pg_env.runtime_async_url), use_null_pool=True)
        migrator_engine = create_engine(pg_env.migrator_sync_url, poolclass=NullPool)
        captured_ssml: list[str] = []

        class _SpyTTS:
            voice_id = VIETNAMESE_VOICE
            provider_name = "spy-mock"

            async def synthesize_mp3(self, *, ssml_payload: str, timeout_seconds: float) -> bytes:
                captured_ssml.append(ssml_payload)
                return b"ID3\x04\x00\x00\x00\x00\x00\x00\xff\xfb\x90\x00" + b"\x00" * 64

        clock_ctl = SteppableDbClock()
        try:
            with clock_ctl.install(monkeypatch):
                async with app.router.lifespan_context(app):
                    app.state.tts_adapter = _SpyTTS()
                    transport = ASGITransport(app=app)
                    async with (
                        AsyncClient(transport=transport, base_url=ORIGIN) as client_a,
                        AsyncClient(transport=transport, base_url=ORIGIN) as client_b,
                        AsyncClient(transport=transport, base_url=ORIGIN) as client_c,
                    ):
                        assert (
                            await client_a.post("/api/v1/demo/sessions", headers=_csrf())
                        ).status_code == 201
                        assert (
                            await client_b.post("/api/v1/demo/sessions", headers=_csrf())
                        ).status_code == 201
                        assert (
                            await client_c.post("/api/v1/demo/sessions", headers=_csrf())
                        ).status_code == 201

                        conv_a = (
                            await client_a.post("/api/v1/conversations", headers=_csrf())
                        ).json()["data"]["conversationId"]

                        # Create draft 1 -> TTS 200 + VND formatting + XML safety
                        turn1 = await client_a.post(
                            f"/api/v1/conversations/{conv_a}/messages",
                            headers=_csrf(),
                            json={"text": "Chuyển cho mẹ 500 nghìn"},
                        )
                        assert turn1.status_code == 200
                        resp_id_1 = turn1.json()["data"]["responseId"]
                        draft_id_1 = turn1.json()["data"]["draftId"]

                        r_tts = await client_a.post(
                            "/api/v1/voice/speech",
                            headers=_csrf(),
                            json={"responseId": resp_id_1},
                        )
                        assert r_tts.status_code == 200
                        assert r_tts.headers["content-type"].startswith("audio/mpeg")
                        assert r_tts.headers["cache-control"] == "no-store"
                        assert r_tts.headers["x-request-id"]
                        assert r_tts.content.startswith(b"ID3")
                        assert "500.000 đồng" in captured_ssml[-1]
                        ET.fromstring(captured_ssml[-1])

                        # Cross-session BOLA & unknown UUID -> 404 RESOURCE_NOT_FOUND
                        r_bola = await client_b.post(
                            "/api/v1/voice/speech",
                            headers=_csrf(),
                            json={"responseId": resp_id_1},
                        )
                        assert r_bola.status_code == 404
                        assert r_bola.json()["error"]["code"] == "RESOURCE_NOT_FOUND"

                        r_missing = await client_a.post(
                            "/api/v1/voice/speech",
                            headers=_csrf(),
                            json={"responseId": str(uuid4())},
                        )
                        assert r_missing.status_code == 404

                        # Stale 1: PATCH draft v1->v2 -> 409 SPEECH_SOURCE_STALE
                        assert (
                            await client_a.patch(
                                f"/api/v1/drafts/{draft_id_1}",
                                headers=_csrf(),
                                json={"expectedVersion": 1, "amountVnd": 600_000},
                            )
                        ).status_code == 200
                        r_stale_patch = await client_a.post(
                            "/api/v1/voice/speech",
                            headers=_csrf(),
                            json={"responseId": resp_id_1},
                        )
                        assert r_stale_patch.status_code == 409
                        assert r_stale_patch.json()["error"]["code"] == "SPEECH_SOURCE_STALE"

                        # Stale 2: Cancel draft -> 409 SPEECH_SOURCE_STALE
                        turn2 = (
                            await client_a.post(
                                f"/api/v1/conversations/{conv_a}/messages",
                                headers=_csrf(),
                                json={"text": "Thanh toán tiền điện tháng này"},
                            )
                        ).json()["data"]
                        resp_id_2 = turn2["responseId"]
                        draft_id_2 = turn2["draftId"]
                        assert (
                            await client_a.post(
                                f"/api/v1/drafts/{draft_id_2}/cancel",
                                headers=_csrf(),
                                json={"expectedVersion": 1},
                            )
                        ).status_code == 200
                        r_stale_cancel = await client_a.post(
                            "/api/v1/voice/speech",
                            headers=_csrf(),
                            json={"responseId": resp_id_2},
                        )
                        assert r_stale_cancel.status_code == 409
                        assert r_stale_cancel.json()["error"]["code"] == "SPEECH_SOURCE_STALE"

                        # Stale 3: Confirm draft SUCCEEDED -> 409 SPEECH_SOURCE_STALE
                        turn3 = (
                            await client_a.post(
                                f"/api/v1/conversations/{conv_a}/messages",
                                headers=_csrf(),
                                json={"text": "Đặt 2 vé xem phim dưới 400 nghìn"},
                            )
                        ).json()["data"]
                        resp_id_3 = turn3["responseId"]
                        draft_id_3 = turn3["draftId"]
                        assert (
                            await client_a.post(
                                f"/api/v1/drafts/{draft_id_3}/confirm",
                                headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                                json={"expectedVersion": 1, "demoPin": "246810"},
                            )
                        ).status_code == 200
                        r_stale_conf = await client_a.post(
                            "/api/v1/voice/speech",
                            headers=_csrf(),
                            json={"responseId": resp_id_3},
                        )
                        assert r_stale_conf.status_code == 409
                        assert r_stale_conf.json()["error"]["code"] == "SPEECH_SOURCE_STALE"

                        # Stale 4: Draft TTL expired -> 409 SPEECH_SOURCE_STALE
                        turn4 = (
                            await client_a.post(
                                f"/api/v1/conversations/{conv_a}/messages",
                                headers=_csrf(),
                                json={"text": "Chuyển cho An 100 nghìn"},
                            )
                        ).json()["data"]
                        resp_id_4 = turn4["responseId"]
                        with migrator_engine.connect() as mconn:
                            db_now: datetime = mconn.execute(
                                text("SELECT clock_timestamp()")
                            ).scalar_one()
                        clock_ctl.pin(db_now + timedelta(minutes=11))
                        r_stale_ttl = await client_a.post(
                            "/api/v1/voice/speech",
                            headers=_csrf(),
                            json={"responseId": resp_id_4},
                        )
                        assert r_stale_ttl.status_code == 409
                        assert r_stale_ttl.json()["error"]["code"] == "SPEECH_SOURCE_STALE"
                        clock_ctl.unpin()

                        # Rate limit: 6/min on fresh session C -> 7th returns 429 + Retry-After
                        conv_c = (
                            await client_c.post("/api/v1/conversations", headers=_csrf())
                        ).json()["data"]["conversationId"]
                        turn_c = (
                            await client_c.post(
                                f"/api/v1/conversations/{conv_c}/messages",
                                headers=_csrf(),
                                json={"text": "Số dư ví còn bao nhiêu?"},
                            )
                        ).json()["data"]
                        resp_c = turn_c["responseId"]
                        for _ in range(6):
                            ok_c = await client_c.post(
                                "/api/v1/voice/speech",
                                headers=_csrf(),
                                json={"responseId": resp_c},
                            )
                            assert ok_c.status_code == 200
                        r_rl = await client_c.post(
                            "/api/v1/voice/speech",
                            headers=_csrf(),
                            json={"responseId": resp_c},
                        )
                        assert r_rl.status_code == 429
                        assert r_rl.json()["error"]["code"] == "RATE_LIMITED"
                        assert int(r_rl.headers["retry-after"]) >= 1
        finally:
            migrator_engine.dispose()
