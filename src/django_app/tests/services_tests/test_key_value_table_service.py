import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from tables.exceptions import (
    KeyValueEntryKeyInvalidError,
    KeyValueModeDeniedError,
    KeyValueEntryValueTooLargeError,
    KeyValueTableNotFoundError,
)
from tables.models import KeyValueTable, KeyValueTableEntry, Session

from rbac.models import OrganizationUser, Role, RolePermission
from rbac.models.enums import Permission, ResourceType
from tables.services.key_value_table_service import KeyValueTableService
from rbac.exceptions import OrgMembershipRequiredError
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


@pytest.fixture
def table(default_org) -> KeyValueTable:
    return KeyValueTable.objects.create(org=default_org, name="Customers")


@pytest.fixture
def service() -> KeyValueTableService:
    return KeyValueTableService()


@pytest.mark.django_db
def test_write_then_read_returns_only_stored_keys(service, table):
    service.write(table, {"a": 1, "b": {"nested": [1, 2]}, "c": None})
    assert service.read(table, ["a", "b", "c", "missing"]) == {
        "a": 1,
        "b": {"nested": [1, 2]},
        "c": None,
    }


@pytest.mark.django_db
def test_write_overwrites_existing_key_and_records_session(service, table, graph):
    session = Session.objects.create(graph=graph, status=Session.SessionStatus.RUN)
    service.write(table, {"a": "old"})
    created_at = KeyValueTableEntry.objects.get(table=table, key="a").created_at

    service.write(table, {"a": "new"}, session=session)

    entry = KeyValueTableEntry.objects.get(table=table, key="a")
    assert entry.value == "new"
    assert entry.updated_by_session_id == session.id
    assert entry.created_at == created_at
    assert entry.updated_at >= created_at


@pytest.mark.django_db
def test_write_returns_only_keys_that_did_not_exist(service, table):
    assert service.write(table, {"a": 1}) == ["a"]
    assert service.write(table, {"b": 2, "a": 3}) == ["b"]
    assert service.write(table, {"a": 4, "b": 5}) == []


@pytest.mark.django_db
def test_write_locks_the_table_then_upserts_rows_in_key_order(service, table):
    service.write(table, {"a": 1})

    with CaptureQueriesContext(connection) as queries:
        service.write(table, {"b": 1, "_z": 2, "B": 3, "a": 4})

    statements = [query["sql"] for query in queries.captured_queries]
    # The table row is locked before any entry is touched, so a concurrent table delete
    # cannot leave entries behind.
    [lock_index] = [index for index, sql in enumerate(statements) if "FOR KEY SHARE" in sql]
    assert '"tables_keyvaluetable"' in statements[lock_index]
    first_entry_index = next(
        index for index, sql in enumerate(statements) if "tables_keyvaluetableentry" in sql
    )
    assert lock_index < first_entry_index
    [insert] = [sql for sql in statements if sql.startswith("INSERT")]
    values = insert.split(" VALUES ", 1)[1].split(" ON CONFLICT", 1)[0]
    # Code-point ("C" collation) order, the order the delete locks rows in.
    assert re.findall(r"'(_z|B|a|b)'", values) == ["B", "_z", "a", "b"]
    assert service.read(table, ["a", "b"]) == {"a": 4, "b": 1}


@pytest.mark.django_db
def test_write_to_a_table_deleted_meanwhile_is_not_found(service, table):
    stale = KeyValueTable.objects.get(pk=table.pk)
    KeyValueTable.objects.filter(pk=table.pk).delete()

    with pytest.raises(KeyValueTableNotFoundError):
        service.write(stale, {"a": 1})

    assert not KeyValueTableEntry.objects.filter(table_id=table.pk).exists()


@pytest.mark.django_db
def test_write_rejects_oversized_value(service, table):
    with pytest.raises(KeyValueEntryValueTooLargeError):
        service.write(table, {"big": "x" * (256 * 1024)})
    assert not KeyValueTableEntry.objects.filter(table=table).exists()


# Keep identical to the resolved-key parity table in crew tests/graph/test_key_value_node.py.
VALID_RESOLVED_KEYS = ["k", "_", "user_42", "a" * 512]
INVALID_RESOLVED_KEYS = [
    "",
    "4_user",
    "user_4 2",
    "user_-1",
    "user_1.5",
    "user_é",
    "a{b}",
    "k\n",
    "a" * 513,
]


@pytest.mark.django_db
@pytest.mark.parametrize("key", VALID_RESOLVED_KEYS)
def test_valid_resolved_keys_are_written_read_and_deleted(service, table, key):
    assert service.write(table, {key: 1}) == [key]
    assert service.read(table, [key]) == {key: 1}
    assert service.delete(table, [key]) == {key: 1}


@pytest.mark.django_db
@pytest.mark.parametrize("bad_key", INVALID_RESOLVED_KEYS)
def test_write_rejects_invalid_key(service, table, bad_key):
    with pytest.raises(KeyValueEntryKeyInvalidError):
        service.write(table, {"good": 1, bad_key: 1})
    assert not KeyValueTableEntry.objects.filter(table=table).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("operation", ["read", "delete"])
def test_read_and_delete_reject_invalid_key(service, table, operation):
    # An old row whose key predates the rule. The full key table is pinned on write above.
    bad_key = "user-1"
    KeyValueTableEntry.objects.create(table=table, key=bad_key, value=1)

    with pytest.raises(KeyValueEntryKeyInvalidError):
        getattr(service, operation)(table, ["good", bad_key])

    assert KeyValueTableEntry.objects.filter(table=table).count() == 1


@pytest.mark.django_db
def test_delete_returns_deleted_values_without_missing_keys(service, table, default_org):
    other = KeyValueTable.objects.create(org=default_org, name="Other")
    service.write(other, {"a": "theirs"})
    service.write(table, {"a": {"name": "Ann", "tags": [1]}, "b": 2, "stored_null": None})

    deleted = service.delete(table, ["a", "missing", "stored_null"])

    assert deleted == {"a": {"name": "Ann", "tags": [1]}, "stored_null": None}
    assert service.read(table, ["a", "b", "stored_null"]) == {"b": 2}
    assert service.read(other, ["a"]) == {"a": "theirs"}


@pytest.mark.django_db
def test_delete_locks_reads_and_deletes_the_same_rows_in_one_transaction(service, table):
    service.write(table, {"a": 1, "b": 2})
    locked_ids = set(KeyValueTableEntry.objects.filter(table=table).values_list("pk", flat=True))

    with CaptureQueriesContext(connection) as queries:
        assert service.delete(table, ["a", "b"]) == {"a": 1, "b": 2}

    statements = [query["sql"] for query in queries.captured_queries]
    # pytest-django already runs the test in a transaction, so the service's atomic block
    # shows up as a savepoint around the lock and the delete.
    assert statements[0].startswith("SAVEPOINT")
    assert statements[-1].startswith("RELEASE SAVEPOINT")
    [select, delete] = statements[1:-1]
    assert select.startswith("SELECT") and select.endswith("FOR UPDATE")
    # Locked in the one order every multi-row writer uses, so two requests cannot deadlock.
    assert re.search(r'ORDER BY "tables_keyvaluetableentry"\."key" COLLATE "C" ASC FOR UPDATE$', select)
    # Deleted by the locked primary keys, not by key again: a row written under the same
    # key after the lock could not be the one reported.
    delete_where = delete.split(" WHERE ", 1)[1]
    [deleted_ids] = re.findall(r'"tables_keyvaluetableentry"\."id" IN \(([^)]*)\)', delete_where)
    assert {int(pk) for pk in deleted_ids.split(",")} == locked_ids
    assert '"key"' not in delete_where
    assert not KeyValueTableEntry.objects.filter(table=table).exists()


@pytest.fixture
def acme_table(acme) -> KeyValueTable:
    return KeyValueTable.objects.create(org=acme, name="Acme customers")


def _acme_user(django_user_model, acme, bits: int):
    role = Role.objects.create(name=f"Key-Value tables {bits}", org=acme, is_built_in=False)
    RolePermission.objects.create(
        role=role, resource_type=ResourceType.KEY_VALUE_TABLES, permissions=bits
    )
    user = django_user_model.objects.create_user(
        email=f"key-value-tables-{bits}@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=role)
    return user


R = int(Permission.READ)
C = int(Permission.CREATE)
U = int(Permission.UPDATE)
D = int(Permission.DELETE)

# (bits, mode, permitted). Write needs C and U: C or U alone is not enough. Delete needs R and
# D: D alone would let a delete node reveal values the role cannot view.
CONFIGURE_CASES = [
    pytest.param(0, "read", False, id="none-read"),
    pytest.param(R, "read", True, id="R-read"),
    pytest.param(R | C, "write", False, id="RC-write"),
    pytest.param(R | U, "write", False, id="RU-write"),
    pytest.param(R | C | U, "write", True, id="RCU-write"),
    pytest.param(D, "delete", False, id="D-delete"),
    pytest.param(R | D, "delete", True, id="RD-delete"),
]


@pytest.mark.django_db
@pytest.mark.parametrize("bits, mode, permitted", CONFIGURE_CASES)
def test_assert_can_configure_needs_every_permission_of_the_mode(
    service, acme_table, acme, django_user_model, bits, mode, permitted
):
    user = _acme_user(django_user_model, acme, bits)

    assert service.can_configure(user, acme_table, mode) is permitted
    if permitted:
        service.assert_can_configure(user, acme_table, mode)
    else:
        with pytest.raises(KeyValueModeDeniedError) as error:
            service.assert_can_configure(user, acme_table, mode)
        assert error.value.get_codes() == "key_value_mode_denied"


@pytest.mark.django_db
def test_assert_can_configure_denies_member_of_another_org(service, beta, admin_acme):
    mode = "read"
    beta_table = KeyValueTable.objects.create(org=beta, name="Beta customers")

    with pytest.raises(OrgMembershipRequiredError):
        service.assert_can_configure(admin_acme, beta_table, mode)
    assert service.can_configure(admin_acme, beta_table, mode) is False


@pytest.mark.django_db
def test_delete_table_already_deleted_meanwhile_is_not_found(service, table):
    # What a second DELETE sees once the first one, which held the row lock, has committed.
    stale = KeyValueTable.objects.get(pk=table.pk)
    KeyValueTable.objects.filter(pk=table.pk).delete()

    with pytest.raises(KeyValueTableNotFoundError) as error:
        service.delete_table(stale, deleted_by=None)

    assert error.value.status_code == 404
    assert error.value.default_code == "key_value_table_not_found"
