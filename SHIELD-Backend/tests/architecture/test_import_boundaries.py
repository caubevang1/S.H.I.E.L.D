import ast
from pathlib import Path

from app.core.config import Settings
from app.main import create_app

BACKEND_ROOT = Path(__file__).resolve().parents[2]
AGENT_DIR = BACKEND_ROOT / "app" / "modules" / "agent"
APP_DIR = BACKEND_ROOT / "app"

FORBIDDEN_AGENT_PREFIXES = (
    "sqlalchemy",
    "psycopg",
    "app.core.database",
    "app.modules.wallet",
    "app.modules.ledger",
    "app.modules.transaction",
    "app.modules.identity",
    "app.modules.agentshield.mandate",
    "app.modules.agentshield.policy",
)

FORBIDDEN_AGENT_CONFIG_NAMES = (
    "MANDATE_HMAC_KEY",
    "DATABASE_URL",
    "DEMO_PIN_HASH",
    "mandate_hmac_key",
    "database_url",
    "demo_pin",
)

FORBIDDEN_APP_TERMS = (
    "SHIELD-Arena",
    "shield_arena",
    "shield_off",
    "SHIELD_OFF",
    "/arena/runs",
)


def _iter_python_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.py") if p.is_file())


def _extract_imported_modules(file_path: Path) -> list[str]:
    tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
    imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imports.append(node.module)
    return imports


def test_agent_module_import_boundaries() -> None:
    """Enforce Doc 12 §12.5.2: agent must never import DB, wallet, ledger, confirm, or PIN."""
    agent_files = _iter_python_files(AGENT_DIR)
    assert agent_files, "Expected Python modules in app/modules/agent/"

    for py_file in agent_files:
        rel = py_file.relative_to(BACKEND_ROOT)
        imported = _extract_imported_modules(py_file)
        for mod in imported:
            for forbidden in FORBIDDEN_AGENT_PREFIXES:
                assert not (mod == forbidden or mod.startswith(f"{forbidden}.")), (
                    f"Architecture violation in {rel}: forbidden import '{mod}'"
                )
            if mod.startswith("httpx"):
                assert "providers" in py_file.parts, (
                    f"Architecture violation in {rel}: httpx allowed only in agent/providers/"
                )

        source = py_file.read_text(encoding="utf-8")
        for secret_name in FORBIDDEN_AGENT_CONFIG_NAMES:
            assert secret_name not in source, (
                f"Architecture violation in {rel}: forbidden secret reference '{secret_name}'"
            )


def test_protected_app_contains_no_arena_or_shield_off_references() -> None:
    """Enforce Doc 06/09/10: protected backend must never bundle Arena or Shield OFF."""
    for py_file in _iter_python_files(APP_DIR):
        rel = py_file.relative_to(BACKEND_ROOT)
        source = py_file.read_text(encoding="utf-8")
        for term in FORBIDDEN_APP_TERMS:
            assert term not in source, (
                f"Isolation violation in {rel}: forbidden Arena/OFF reference '{term}'"
            )


def test_tool_gateway_has_no_confirm_policy_mandate_or_ledger_write_imports() -> None:
    """Enforce VT-12 / Doc 10 §10.6: ToolGateway cannot import confirm/policy/mandate/ledger."""
    gateway_file = APP_DIR / "modules" / "agentshield" / "gateway.py"
    tree = ast.parse(gateway_file.read_text(encoding="utf-8"), filename=str(gateway_file))

    forbidden_modules = (
        "app.modules.transaction.confirm_service",
        "app.modules.transaction.reconciliation",
        "app.modules.agentshield.policy",
        "app.modules.ledger",
        "app.modules.identity.security",
    )
    forbidden_mandate_symbols = {
        "compute_mandate_mac",
        "verify_mandate_mac",
        "compute_confirmation_fingerprint",
        "parse_idempotency_key_digest",
    }

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                for forbidden in forbidden_modules:
                    assert not (
                        alias.name == forbidden or alias.name.startswith(f"{forbidden}.")
                    ), f"Gateway import violation: {alias.name}"
        elif isinstance(node, ast.ImportFrom) and node.module:
            for forbidden in forbidden_modules:
                assert not (
                    node.module == forbidden or node.module.startswith(f"{forbidden}.")
                ), f"Gateway import violation: {node.module}"
            if node.module == "app.modules.agentshield.mandate":
                imported_names = {a.name for a in node.names}
                overlap = imported_names & forbidden_mandate_symbols
                assert not overlap, f"Gateway imported forbidden mandate symbols: {overlap}"
        elif isinstance(node, ast.ClassDef) and node.name == "ToolGateway":
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    lower_name = item.name.lower()
                    for forbidden_verb in (
                        "confirm",
                        "approve",
                        "sign",
                        "debit",
                        "credit",
                        "execute",
                        "reconcil",
                        "verify_pin",
                    ):
                        assert forbidden_verb not in lower_name, (
                            f"ToolGateway exposes forbidden method '{item.name}'"
                        )


def test_public_app_route_inventory_has_no_bypass_or_arena_routes() -> None:
    """Enforce VT-12 / Doc 07: app routes exactly match contract with zero internal/Arena bypass."""
    expected_routes = {
        ("GET", "/healthz"),
        ("GET", "/readyz"),
        ("POST", "/api/v1/auth/register"),
        ("POST", "/api/v1/auth/login"),
        ("POST", "/api/v1/auth/logout"),
        ("GET", "/api/v1/auth/me"),
        ("POST", "/api/v1/auth/change-pin"),
        ("POST", "/api/v1/auth/change-password"),
        ("POST", "/api/v1/demo/sessions"),
        ("POST", "/api/v1/demo/reset"),
        ("GET", "/api/v1/wallet"),
        ("POST", "/api/v1/wallet/topup"),
        ("GET", "/api/v1/wallet/bills"),
        ("GET", "/api/v1/wallet/activity"),
        ("GET", "/api/v1/contacts"),
        ("POST", "/api/v1/contacts"),
        ("DELETE", "/api/v1/contacts/{contact_id}"),
        ("POST", "/api/v1/conversations"),
        ("POST", "/api/v1/conversations/{conversation_id}/messages"),
        ("POST", "/api/v1/voice/transcriptions"),
        ("POST", "/api/v1/voice/speech"),
        ("GET", "/api/v1/drafts/{draft_id}"),
        ("PATCH", "/api/v1/drafts/{draft_id}"),
        ("POST", "/api/v1/drafts/{draft_id}/cancel"),
        ("POST", "/api/v1/drafts/{draft_id}/confirm"),
        ("GET", "/api/v1/confirmations/status"),
        ("GET", "/api/v1/transactions/{transaction_id}"),
        ("GET", "/api/v1/transactions"),
        ("GET", "/api/v1/security/events"),
        ("GET", "/api/v1/autopay-mandates"),
        ("POST", "/api/v1/autopay-mandates"),
        ("POST", "/api/v1/autopay-mandates/{standing_mandate_id}/revoke"),
    }

    app = create_app(
        Settings(
            environment="test",
            enable_internal_readyz=False,
            expose_openapi=False,
        ),
        use_null_pool=True,
    )
    assert app.openapi_url is None
    assert app.docs_url is None
    assert app.redoc_url is None

    spec = app.openapi()
    routes: set[tuple[str, str]] = set()
    for path, methods in spec["paths"].items():
        for method in methods:
            if method.lower() in {"get", "post", "patch", "put", "delete"}:
                routes.add((method.upper(), path))

    assert routes == expected_routes
    for _, path in routes:
        lower = path.lower()
        for banned in ("arena", "shield", "reconcil", "admin", "debug", "override", "docs"):
            assert banned not in lower, f"Forbidden route path found: {path}"


def test_autopay_execution_is_reachable_only_from_conversation_and_autopay_api() -> None:
    """Tiered Autonomy (T-22): PIN-less execution has exactly two sanctioned callers."""
    allowed = {
        APP_DIR / "modules" / "conversation" / "service.py",
        APP_DIR / "api" / "v1" / "autopay.py",
        APP_DIR / "modules" / "transaction" / "autopay_service.py",
        APP_DIR / "modules" / "identity" / "service.py",
    }
    for path in APP_DIR.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "autopay_service" in text or "try_execute_within_standing_mandate" in text:
            assert path in allowed, f"Unexpected autopay_service reference in {path}"
    conv = (APP_DIR / "modules" / "conversation" / "service.py").read_text(encoding="utf-8")
    assert "try_execute_within_standing_mandate" in conv
    api = (APP_DIR / "api" / "v1" / "autopay.py").read_text(encoding="utf-8")
    assert "try_execute_within_standing_mandate" not in api
    identity = (APP_DIR / "modules" / "identity" / "service.py").read_text(encoding="utf-8")
    assert "try_execute_within_standing_mandate" not in identity
    for path in (APP_DIR / "modules" / "agent").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "standing_mandate" not in text.replace("list_autopay_mandates", ""), path
