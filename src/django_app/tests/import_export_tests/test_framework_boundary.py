"""The import/export framework imports no domain models.

Every domain registers its strategies and hooks with the framework, so the framework may
depend on rbac, on the base models of `tables` and on `tables` infrastructure, but never on
a model of `tables` or on any domain app. An import from one of them, even inside a
function, puts a domain back into the framework. The framework's old home under `tables`
is gone, with no module left behind that re-exports it.
"""

import ast
import importlib.util
from pathlib import Path

FRAMEWORK_DIRECTORY = Path(__file__).resolve().parents[2] / "import_export"
FORBIDDEN_PACKAGES = ("agents", "ai_models", "tools", "proxies", "knowledge", "realtime")
ALLOWED_TABLES_MODELS_MODULE = "tables.models.base_models"

# Framework modules that lived under `tables.import_export` before they moved.
MOVED_FRAMEWORK_MODULES = (
    "tables.import_export.registry",
    "tables.import_export.id_mapper",
    "tables.import_export.schemas",
    "tables.import_export.archive",
    "tables.import_export.strategies.base",
    "tables.import_export.services.export_service",
    "tables.import_export.services.import_service",
    "tables.import_export.services.inspect_service",
    "tables.import_export.version_conversions",
    "tables.import_export.export_format_strategies",
    "tables.import_export.export_tabular_projections.base",
)


def _imported_names(tree: ast.AST) -> list[str]:
    """The full dotted name of everything imported: `from x import y` gives `x.y`."""
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.extend(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def _is_forbidden(imported_name: str) -> bool:
    if imported_name.split(".")[0] in FORBIDDEN_PACKAGES:
        return True
    if imported_name == "tables.models" or imported_name.startswith("tables.models."):
        return not (
            imported_name == ALLOWED_TABLES_MODELS_MODULE
            or imported_name.startswith(f"{ALLOWED_TABLES_MODELS_MODULE}.")
        )
    return False


def test_no_framework_module_imports_a_domain_model():
    framework_files = sorted(FRAMEWORK_DIRECTORY.rglob("*.py"))
    assert FRAMEWORK_DIRECTORY / "registry.py" in framework_files, "the import_export app is missing"

    forbidden_imports = []
    for path in framework_files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        forbidden_imports.extend(
            f"{path.relative_to(FRAMEWORK_DIRECTORY).as_posix()}: {imported_name}"
            for imported_name in _imported_names(tree)
            if _is_forbidden(imported_name)
        )

    assert forbidden_imports == []


def _module_exists(module_name: str) -> bool:
    try:
        return importlib.util.find_spec(module_name) is not None
    except ModuleNotFoundError:
        # A parent package is gone too.
        return False


def test_the_framework_no_longer_lives_under_tables():
    still_present = [
        module_name for module_name in MOVED_FRAMEWORK_MODULES if _module_exists(module_name)
    ]

    assert still_present == []
