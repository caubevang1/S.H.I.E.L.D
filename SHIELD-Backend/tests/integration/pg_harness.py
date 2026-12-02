from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

import psycopg
from alembic import command
from alembic.config import Config
from sqlalchemy import URL, create_engine, text
from sqlalchemy.pool import NullPool

BACKEND_ROOT = Path(__file__).resolve().parents[2]
REVISION = "0006_standing_mandates"


@dataclass(frozen=True, slots=True)
class PgTestEnv:
    runtime_async_url: str
    migrator_sync_url: str
    runtime_sync_url: str


def _find_pg16_bin() -> Path:
    candidates: list[Path] = []
    if pg_config := shutil.which("pg_config"):
        candidates.append(Path(subprocess.check_output([pg_config, "--bindir"], text=True).strip()))
    candidates.extend([
        Path("/opt/homebrew/opt/postgresql@16/bin"),
        Path("/usr/local/opt/postgresql@16/bin"),
        Path("/usr/lib/postgresql/16/bin"),
    ])
    for bin_dir in candidates:
        postgres_bin = bin_dir / "postgres"
        if postgres_bin.is_file():
            ver = subprocess.check_output([str(postgres_bin), "--version"], text=True)
            if re.search(r"\b16\.", ver):
                return bin_dir
    raise RuntimeError("PostgreSQL 16 binaries not found")


def _run_alembic_upgrade(migrator_sync_url: str) -> None:
    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic").replace("%", "%%"))
    engine = create_engine(migrator_sync_url, poolclass=NullPool, hide_parameters=True)
    try:
        with engine.begin() as conn:
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, "head")
            rev: str | None = conn.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one_or_none()
            assert rev == REVISION
    finally:
        engine.dispose()


@contextmanager
def disposable_pg16_database() -> Iterator[PgTestEnv]:
    """Use CI TEST_DATABASE_URL + MIGRATION_DATABASE_URL if set, else spin up a temp PG16."""
    ci_runtime = os.environ.get("TEST_DATABASE_URL")
    ci_migrator = os.environ.get("MIGRATION_DATABASE_URL")
    if ci_runtime and ci_migrator:
        _run_alembic_upgrade(ci_migrator)
        yield PgTestEnv(
            runtime_async_url=ci_runtime,
            migrator_sync_url=ci_migrator,
            runtime_sync_url=ci_runtime,
        )
        return

    pg_bin = _find_pg16_bin()
    clean_env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("PG")
    }
    clean_env["LANG"] = "C"

    with tempfile.TemporaryDirectory(prefix="shield-m1-", dir="/tmp") as socket_dir:
        data_dir = Path(socket_dir) / "data"
        marker = uuid4().hex
        subprocess.run(
            [
                str(pg_bin / "initdb"),
                "-D",
                str(data_dir),
                "-A",
                "trust",
                "-U",
                "shield_bootstrap",
                "--no-locale",
                "--encoding=UTF8",
            ],
            env=clean_env,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        pg_opts = shlex.join([
            "-c",
            "listen_addresses=",
            "-k",
            socket_dir,
            "-p",
            "5432",
            "-c",
            "unix_socket_permissions=0700",
            "-c",
            f"shield.m1_run={marker}",
            "-c",
            "log_min_error_statement=panic",
            "-c",
            "log_parameter_max_length_on_error=0",
        ])
        pg_ctl = [str(pg_bin / "pg_ctl"), "-D", str(data_dir), "-w", "-t", "20"]
        subprocess.run(
            [*pg_ctl, "-l", str(Path(socket_dir) / "postgres.log"), "-o", pg_opts, "start"],
            env=clean_env,
            check=True,
            stdout=subprocess.DEVNULL,
        )
        try:
            db_name = "shield_m1_test"
            with psycopg.connect(
                host=socket_dir,
                port=5432,
                dbname="postgres",
                user="shield_bootstrap",
                connect_timeout=5,
                autocommit=True,
            ) as conn:
                conn.execute("CREATE ROLE shield_migrator LOGIN")
                conn.execute("CREATE ROLE shield_runtime LOGIN")
                conn.execute(f"CREATE DATABASE {db_name} OWNER shield_migrator")
                conn.execute(f"REVOKE ALL ON DATABASE {db_name} FROM PUBLIC")
                conn.execute(f"GRANT CONNECT ON DATABASE {db_name} TO shield_runtime")

            migrator_url = URL.create(
                "postgresql+psycopg",
                username="shield_migrator",
                database=db_name,
                query={"host": socket_dir, "port": "5432"},
            ).render_as_string(hide_password=False)
            runtime_url = URL.create(
                "postgresql+psycopg",
                username="shield_runtime",
                database=db_name,
                query={"host": socket_dir, "port": "5432"},
            ).render_as_string(hide_password=False)

            _run_alembic_upgrade(migrator_url)
            yield PgTestEnv(
                runtime_async_url=runtime_url,
                migrator_sync_url=migrator_url,
                runtime_sync_url=runtime_url,
            )
        finally:
            if (data_dir / "postmaster.pid").is_file():
                subprocess.run(
                    [*pg_ctl, "-m", "fast", "stop"],
                    env=clean_env,
                    check=True,
                    stdout=subprocess.DEVNULL,
                )


def session_row_for_client(migrator_engine: Any, client: Any) -> tuple[Any, ...]:
    """Return (id, subject_id, demo_pin_hash) of the demo session behind ``client``'s cookie.

    Integration tests share one database in CI (TEST_DATABASE_URL), so a test must never pick
    "any" session (``LIMIT 1``) — it must resolve its own session from the cookie it holds.
    """
    import hashlib

    raw_token = client.cookies.get("__Host-shield_sid")
    assert raw_token, "client has no S.H.I.E.L.D session cookie"
    digest = hashlib.sha256(raw_token.encode("utf-8")).digest()
    with migrator_engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT id, subject_id, demo_pin_hash FROM demo_sessions "
                "WHERE token_digest = :d"
            ),
            {"d": digest},
        ).one()
    return tuple(row)
