from piccolo.columns import (
    JSONB,
    Boolean,
    ForeignKey,
    OnDelete,
    Serial,
    Text,
    Timestamptz,
    Varchar,
)
from piccolo.columns.defaults.timestamptz import TimestamptzNow
from piccolo.table import Table

from manager.domain.enums import VenvStatus, WheelStatus


class VenvTable(Table, tablename="venv"):
    id: Serial
    name = Varchar()
    libs = JSONB(default=list)
    hash = Varchar(null=True, default=None)
    status = Varchar(length=20, choices=VenvStatus, default=VenvStatus.DECLARED)
    # Why the last build failed. `error` holds the failure's own words only when they
    # name nothing but the user's input; what a client reads is chosen from the code.
    error_code = Varchar(null=True, default=None)
    error = Text(null=True, default=None)
    # Unique where set, by a partial index (see the migration).
    system_key = Varchar(null=True, default=None)
    scope = Varchar(null=True, default=None)
    created_at = Timestamptz(default=TimestamptzNow())
    updated_at = Timestamptz(default=TimestamptzNow())


class CustomLibraryTable(Table, tablename="custom_library"):
    id: Serial
    # Null until a wheel -- uploaded directly, or built from a source archive -- names
    # the library; a partial unique index (see the migration) still keeps every named
    # row distinct, since Postgres never treats two nulls as a clash.
    name = Varchar(null=True, default=None)
    # The name is unique per scope, not globally (see the migration).
    scope = Varchar(null=True, default=None)
    is_deleted = Boolean(default=False)
    created_at = Timestamptz(default=TimestamptzNow())
    updated_at = Timestamptz(default=TimestamptzNow())


class WheelTable(Table, tablename="wheel"):
    id: Serial
    library = ForeignKey(references=CustomLibraryTable, on_delete=OnDelete.cascade, null=False)
    source_filename = Varchar(null=True, default=None)
    wheel_filename = Varchar(null=True, default=None)
    upload_sha256 = Varchar(length=64)
    version = Varchar(null=True, default=None)
    status = Varchar(length=20, choices=WheelStatus, default=WheelStatus.DECLARED)
    # Recorded the same way as on the venv table.
    error_code = Varchar(null=True, default=None)
    error = Text(null=True, default=None)
    is_deleted = Boolean(default=False)
    created_at = Timestamptz(default=TimestamptzNow())
