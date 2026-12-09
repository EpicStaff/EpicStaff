from piccolo.apps.migrations.auto.migration_manager import MigrationManager
from piccolo.columns.column_types import Varchar
from piccolo.columns.indexes import IndexMethod

ID = "2026-11-30T12:00:00:000000"
VERSION = "1.36.0"
DESCRIPTION = "Add error_code, what kind of failure a venv or a wheel last had"

ERROR_CODE_PARAMS = {
    "length": 255,
    "default": None,
    "null": True,
    "primary_key": False,
    "unique": False,
    "index": False,
    "index_method": IndexMethod.btree,
    "choices": None,
    "db_column_name": None,
    "secret": False,
}


async def forwards():
    manager = MigrationManager(migration_id=ID, app_name="venvs", description=DESCRIPTION)

    manager.add_column(
        table_class_name="VenvTable",
        tablename="venv",
        column_name="error_code",
        db_column_name="error_code",
        column_class_name="Varchar",
        column_class=Varchar,
        params=ERROR_CODE_PARAMS,
        schema=None,
    )
    manager.add_column(
        table_class_name="WheelTable",
        tablename="wheel",
        column_name="error_code",
        db_column_name="error_code",
        column_class_name="Varchar",
        column_class=Varchar,
        params=ERROR_CODE_PARAMS,
        schema=None,
    )

    return manager
