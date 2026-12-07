import pytest
from django.db import connection
from tables.service_db_grants import (
    DELETE,
    SELECT,
    SERVICE_ROLE_GRANTS,
    UPDATE,
    ServiceRoleGrants,
    TableGrant,
    grant_statements,
)


@pytest.mark.parametrize(
    "table_grant, expected",
    [
        pytest.param(
            TableGrant("tables_session", (SELECT, UPDATE)),
            [
                'REVOKE ALL ON TABLE "tables_session" FROM "test_role"',
                'GRANT SELECT, UPDATE ON TABLE "tables_session" TO "test_role"',
            ],
            id="table-level",
        ),
        pytest.param(
            TableGrant("tables_llmmodel", (), select_columns=("id", "name")),
            [
                'REVOKE ALL ON TABLE "tables_llmmodel" FROM "test_role"',
                'GRANT SELECT ("id", "name") ON TABLE "tables_llmmodel" TO "test_role"',
            ],
            id="columns-only-no-table-level",
        ),
        pytest.param(
            TableGrant(
                "tables_session", (DELETE,), select_columns=("id",), update_columns=("finished_at",)
            ),
            [
                'REVOKE ALL ON TABLE "tables_session" FROM "test_role"',
                'GRANT DELETE ON TABLE "tables_session" TO "test_role"',
                'GRANT SELECT ("id") ON TABLE "tables_session" TO "test_role"',
                'GRANT UPDATE ("finished_at") ON TABLE "tables_session" TO "test_role"',
            ],
            id="columns-next-to-table-level",
        ),
        pytest.param(
            TableGrant("t", (), select_columns=('we"ird',)),
            [
                'REVOKE ALL ON TABLE "t" FROM "test_role"',
                'GRANT SELECT ("we""ird") ON TABLE "t" TO "test_role"',
            ],
            id="column-name-quoted",
        ),
    ],
)
def test_grant_statements_limit_the_role_to_the_listed_privileges(table_grant, expected):
    service_grants = ServiceRoleGrants(
        service="test", role_variable="TEST_DB_USER", tables=(table_grant,)
    )

    assert grant_statements(service_grants, "test_role") == expected


@pytest.mark.django_db
def test_every_granted_table_and_column_exists_after_the_migrations():
    # apply_service_grants runs right after migrate; a column a migration dropped would
    # fail it and stop the container from starting.
    with connection.cursor() as cursor:
        existing_tables = set(connection.introspection.table_names(cursor))
        for service_grants in SERVICE_ROLE_GRANTS:
            for table_grant in service_grants.tables:
                assert table_grant.table in existing_tables, table_grant.table
                columns = {
                    column.name
                    for column in connection.introspection.get_table_description(
                        cursor, table_grant.table
                    )
                }
                granted = {*table_grant.select_columns, *table_grant.update_columns}
                assert granted <= columns, (table_grant.table, sorted(granted - columns))
