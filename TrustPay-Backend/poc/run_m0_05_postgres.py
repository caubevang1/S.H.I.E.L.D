"""Run the PoC against a short-lived PostgreSQL 16 cluster on a private Unix socket."""

import argparse
import os
import re
import shlex
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

import psycopg
from alembic import command
from alembic.config import Config
from sqlalchemy import URL, create_engine, make_url, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

POC = Path(__file__).resolve().parent
DATABASE = "trustpay_m005_test"
MIGRATOR = "m005_migrator"
SERVICE = "m005_service"
REVISION = "m005_001"


def _engine(url: URL) -> Engine:
    return create_engine(url, poolclass=NullPool, hide_parameters=True, connect_args={"connect_timeout": 5, "options": ""})


def checked_test_database() -> tuple[URL, str]:
    try:
        if any(os.environ.get(key) for key in ("PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE")):
            raise ValueError
        url = make_url(os.environ["TEST_DATABASE_URL"])
        marker = os.environ["M005_TEST_CLUSTER"]
        if (
            url.drivername != "postgresql+psycopg" or url.database != DATABASE or url.username != SERVICE
            or url.password is not None or url.host is not None or url.port is not None
            or set(url.query) != {"host", "port"} or url.query["port"] != "5432"
            or not re.fullmatch(r"[0-9a-f]{32}", marker)
        ):
            raise ValueError
        socket_dir = Path(url.query["host"])
        info = socket_dir.stat()
        if (
            socket_dir.parent != Path("/tmp") or not re.fullmatch(r"trustpay-m005-[a-z0-9_]+", socket_dir.name)
            or socket_dir.is_symlink() or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700
            or not stat.S_ISSOCK((socket_dir / ".s.PGSQL.5432").stat().st_mode)
        ):
            raise ValueError

        with _engine(url).connect() as connection:
            server = connection.execute(text("""
                SELECT current_database(), current_user, current_setting('trustpay.m005_run', true),
                       current_setting('server_version_num')::int, current_setting('server_version'),
                       inet_server_addr() IS NULL
                """)).one()
            if server[:3] != (DATABASE, SERVICE, marker) or server[3] // 10000 != 16 or not server[5]:
                raise ValueError
            revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            if revision != REVISION:
                raise ValueError
            return url, server[4]
    except (KeyError, ValueError, TypeError, OSError, SQLAlchemyError):
        raise RuntimeError("M0-05 requires the disposable PostgreSQL 16 cluster and migration from its runner") from None


def _provision(socket_dir: str, marker: str) -> URL:
    with psycopg.connect(host=socket_dir, port=5432, dbname="postgres", user="m005_bootstrap",
                         connect_timeout=5, options="", autocommit=True) as connection:
        connection.execute("CREATE ROLE m005_migrator LOGIN")
        connection.execute("CREATE ROLE m005_service LOGIN")
        connection.execute("CREATE DATABASE trustpay_m005_test OWNER m005_migrator")
        connection.execute("REVOKE ALL ON DATABASE trustpay_m005_test FROM PUBLIC")
        connection.execute("GRANT CONNECT ON DATABASE trustpay_m005_test TO m005_service")

    url = URL.create("postgresql+psycopg", username=MIGRATOR, database=DATABASE,
                     query={"host": socket_dir, "port": "5432"})
    config = Config()
    config.set_main_option("script_location", str(POC / "m005_migrations").replace("%", "%%"))
    with _engine(url).begin() as connection:
        if connection.scalar(text("SELECT current_setting('trustpay.m005_run', true)")) != marker:
            raise RuntimeError("M0-05 migration requires its disposable test cluster")
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
    return url.set(username=SERVICE)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pg-bin", type=Path, help="PostgreSQL 16 bin directory (default: pg_config --bindir)")
    parser.add_argument("pytest_args", nargs=argparse.REMAINDER, help="Optional pytest arguments after --")
    args = parser.parse_args()

    # Ignore inherited libpq defaults and LangSmith settings. The suite uses only local fixtures.
    for key in tuple(os.environ):
        if key.startswith("PG"):
            del os.environ[key]
    env = os.environ.copy()
    env.update(LANGCHAIN_TRACING_V2="false", LANGSMITH_TRACING="false", PYTHONDONTWRITEBYTECODE="1")
    pg_bin = args.pg_bin or Path(subprocess.check_output(["pg_config", "--bindir"], text=True, env=env).strip())
    server_version = subprocess.check_output([pg_bin / "postgres", "--version"], text=True, env=env)
    if re.search(r"\b16\.", server_version) is None:
        parser.error("PostgreSQL 16 is required")

    with tempfile.TemporaryDirectory(prefix="trustpay-m005-", dir="/tmp") as socket_dir:
        data_dir = Path(socket_dir) / "data"
        marker = uuid4().hex
        subprocess.run([pg_bin / "initdb", "-D", data_dir, "-A", "trust", "-U", "m005_bootstrap",
                        "--no-locale", "--encoding=UTF8"], env=env, check=True, stdout=subprocess.DEVNULL)
        options = shlex.join([
            "-c", "listen_addresses=", "-k", socket_dir, "-p", "5432", "-c", "unix_socket_permissions=0700",
            "-c", f"trustpay.m005_run={marker}", "-c", "log_min_error_statement=panic",
            "-c", "log_parameter_max_length_on_error=0", "-c", "log_error_verbosity=terse",
        ])
        pg_ctl = [pg_bin / "pg_ctl", "-D", data_dir, "-w", "-t", "20"]
        try:
            subprocess.run([*pg_ctl, "-l", Path(socket_dir) / "postgres.log", "-o", options, "start"],
                           env=env, check=True, stdout=subprocess.DEVNULL)
            try:
                url = _provision(socket_dir, marker)
            except (psycopg.Error, SQLAlchemyError):
                raise RuntimeError("M0-05 could not provision the disposable PostgreSQL schema") from None
            env.update(TEST_DATABASE_URL=url.render_as_string(), M005_TEST_CLUSTER=marker)
            pytest_args = args.pytest_args
            if pytest_args[:1] == ["--"]:
                pytest_args = pytest_args[1:]
            if not pytest_args:
                pytest_args = ["-q", "-ra", "-s", "--tb=no", str(POC / "test_m0_05_postgres.py")]
            return subprocess.run(
                [sys.executable, "-B", "-m", "pytest", "-o", "asyncio_default_fixture_loop_scope=function",
                 *pytest_args],
                env=env,
            ).returncode
        finally:
            if (data_dir / "postmaster.pid").is_file():
                subprocess.run([*pg_ctl, "-m", "fast", "stop"], env=env, check=True, stdout=subprocess.DEVNULL)


if __name__ == "__main__":
    raise SystemExit(main())
