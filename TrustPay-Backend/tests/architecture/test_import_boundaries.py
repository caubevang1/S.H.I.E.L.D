import ast
from pathlib import Path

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
    "TrustPay-Arena",
    "trustpay_arena",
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
