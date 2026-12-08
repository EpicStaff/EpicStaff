import pytest
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient

from tables.models import Edge, KeyValueNode, KeyValueTable, PythonNode
from rbac.models import Organization, OrganizationUser, Role, RolePermission
from rbac.models.enums import Permission
from tests.error_envelope import error_codes
from tests.fixtures import *  # noqa: F401,F403

R = int(Permission.READ)
C = int(Permission.CREATE)
U = int(Permission.UPDATE)
D = int(Permission.DELETE)


def _save_url(graph_id: int) -> str:
    return reverse("graphs-save-flow", args=[graph_id])


def _detail_url(graph_id: int) -> str:
    return reverse("graphs-detail", args=[graph_id])


@pytest.fixture
def table(default_org) -> KeyValueTable:
    return KeyValueTable.objects.create(org=default_org, name="Customers")


@pytest.fixture
def foreign_table(db) -> KeyValueTable:
    other = Organization.objects.create(name="Foreign org")
    return KeyValueTable.objects.create(org=other, name="Theirs")


@pytest.fixture
def client_with_key_value_tables(db, django_user_model, default_org):
    """Factory: a client whose role has every flows permission and `bits` on key_value_tables."""

    def _make(bits: int) -> APIClient:
        role = Role.objects.create(name=f"Key-Value tables {bits}", org=default_org, is_built_in=False)
        RolePermission.objects.create(role=role, resource_type="flows", permissions=255)
        RolePermission.objects.create(role=role, resource_type="key_value_tables", permissions=bits)
        user = django_user_model.objects.create_user(email=f"pd-{bits}@example.com", password="pw")
        OrganizationUser.objects.create(user=user, org=default_org, role=role)
        client = APIClient()
        client.force_authenticate(user=user)
        client.credentials(HTTP_X_ORGANIZATION_ID=str(default_org.id))
        return client

    return _make


def _node_payload(graph, table, **overrides) -> dict:
    return {
        "graph": graph.id,
        "node_name": "persist-1",
        "key_value_table": table.id if table else None,
        "mode": "read",
        "entries": [{"key": "profile_{variables.user.id}", "value": "variables.customer"}],
        **overrides,
    }


@pytest.mark.django_db
def test_create_key_value_node(auth_client, graph, table):
    payload = {"save_version": graph.save_version, "key_value_node_list": [_node_payload(graph, table)]}
    response = auth_client.post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    node = KeyValueNode.objects.get(graph=graph, node_name="persist-1")
    assert node.key_value_table_id == table.id
    assert node.mode == "read"
    assert node.entries == [{"key": "profile_{variables.user.id}", "value": "variables.customer"}]


@pytest.mark.django_db
def test_graph_detail_includes_key_value_nodes(auth_client, graph, table):
    KeyValueNode.objects.create(graph=graph, node_name="p", key_value_table=table, mode="write",
                                   entries=[{"key": "k", "value": "v"}])
    response = auth_client.get(_detail_url(graph.id))
    assert response.status_code == status.HTTP_200_OK
    assert response.data["key_value_node_list"][0]["mode"] == "write"


@pytest.fixture
def deleted_table_id(default_org) -> int:
    table = KeyValueTable.objects.create(org=default_org, name="Gone")
    table_id = table.id
    table.delete()
    return table_id


def _save_with_other_changes(graph, start_node, table_id) -> dict:
    """A save that also creates a python node and an edge, so a coerced table reference
    can be seen not to cost the rest of the save."""
    key_value_temp_id = "aaaa0000-0000-0000-0000-000000000001"
    return {
        "save_version": graph.save_version,
        "key_value_node_list": [
            {**_node_payload(graph, None), "key_value_table": table_id, "temp_id": key_value_temp_id}
        ],
        "python_node_list": [
            {
                "graph": graph.id,
                "node_name": "python-1",
                "python_code": {"code": "def main(): return 42", "entrypoint": "main", "libraries": []},
            }
        ],
        "edge_list": [
            {"graph": graph.id, "start_node_id": start_node.id, "end_temp_id": key_value_temp_id}
        ],
    }


def _assert_saved_with_no_table(response, graph, start_node) -> None:
    assert response.status_code == status.HTTP_200_OK, response.content
    node = KeyValueNode.objects.get(graph=graph, node_name="persist-1")
    assert node.key_value_table_id is None
    assert PythonNode.objects.filter(graph=graph, node_name="python-1").exists()
    assert Edge.objects.filter(graph=graph, start_node_id=start_node.id, end_node_id=node.id).exists()


@pytest.mark.django_db
def test_deleted_table_id_is_saved_as_no_table(auth_client, graph, start_node, deleted_table_id):
    payload = _save_with_other_changes(graph, start_node, deleted_table_id)

    response = auth_client.post(_save_url(graph.id), payload, format="json")

    _assert_saved_with_no_table(response, graph, start_node)


@pytest.mark.django_db
def test_foreign_org_table_id_is_saved_as_no_table_like_a_deleted_one(
    auth_client, graph, start_node, foreign_table
):
    payload = _save_with_other_changes(graph, start_node, foreign_table.id)

    response = auth_client.post(_save_url(graph.id), payload, format="json")

    _assert_saved_with_no_table(response, graph, start_node)
    assert "Theirs" not in response.content.decode()
    foreign_table.refresh_from_db()
    assert foreign_table.name == "Theirs"
    assert not foreign_table.nodes.exists()


@pytest.mark.django_db
def test_existing_node_still_pointing_at_a_deleted_table_saves(auth_client, graph, table):
    # What an editor left open during the table's deletion sends back for its node.
    node = KeyValueNode.objects.create(graph=graph, node_name="persist-1", key_value_table=table)
    stale_table_id = table.id
    table.delete()
    payload = {
        "save_version": graph.save_version,
        "key_value_node_list": [
            {**_node_payload(graph, None), "id": node.id, "key_value_table": stale_table_id}
        ],
    }

    response = auth_client.post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    node.refresh_from_db()
    assert node.key_value_table_id is None


@pytest.mark.django_db
def test_deleted_table_id_needs_no_key_value_tables_permission(
    client_with_key_value_tables, graph, deleted_table_id
):
    payload = {
        "save_version": graph.save_version,
        "key_value_node_list": [
            {**_node_payload(graph, None), "mode": "write", "key_value_table": deleted_table_id,
             "entries": [{"key": "k", "value": "variables.a"}]}
        ],
    }

    response = client_with_key_value_tables(0).post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert KeyValueNode.objects.get(graph=graph).key_value_table_id is None


@pytest.mark.django_db
@pytest.mark.parametrize("bad_value", ["abc", {"id": 1}])
def test_table_value_that_is_not_an_id_is_rejected(auth_client, graph, bad_value):
    payload = {
        "save_version": graph.save_version,
        "key_value_node_list": [{**_node_payload(graph, None), "key_value_table": bad_value}],
    }

    response = auth_client.post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert not KeyValueNode.objects.filter(graph=graph).exists()


def _entries_of(mode: str) -> list[dict]:
    if mode == "delete":
        return [{"key": "k"}]
    return [{"key": "k", "value": "variables.a"}]


# The full permission-bit matrix is pinned on KeyValueTableService.assert_can_configure;
# these rows prove bulk save enforces it.
@pytest.mark.django_db
@pytest.mark.parametrize(
    "bits, mode, allowed",
    [
        (0, "read", False),
        (R, "read", True),
        (R | C, "write", False),
        (R | C | U, "write", True),
        (D, "delete", False),
        (R | D, "delete", True),
    ],
)
def test_creating_a_node_needs_its_mode_permissions(
    client_with_key_value_tables, graph, table, bits, mode, allowed
):
    payload = {
        "save_version": graph.save_version,
        "key_value_node_list": [_node_payload(graph, table, mode=mode, entries=_entries_of(mode))],
    }
    response = client_with_key_value_tables(bits).post(_save_url(graph.id), payload, format="json")

    if allowed:
        assert response.status_code == status.HTTP_200_OK, response.content
        assert KeyValueNode.objects.get(graph=graph).mode == mode
    else:
        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert error_codes(response.data) == ["key_value_mode_denied"]
        assert not KeyValueNode.objects.filter(graph=graph).exists()


@pytest.mark.django_db
def test_write_node_without_table_needs_no_key_value_tables_permission(
    client_with_key_value_tables, graph
):
    payload = {
        "save_version": graph.save_version,
        "key_value_node_list": [_node_payload(graph, None, mode="write", entries=_entries_of("write"))],
    }
    response = client_with_key_value_tables(R).post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert KeyValueNode.objects.get(graph=graph).key_value_table_id is None


@pytest.fixture
def admin_write_node(graph, table) -> KeyValueNode:
    return KeyValueNode.objects.create(
        graph=graph, node_name="p", key_value_table=table, mode="write",
        entries=[{"key": "k", "value": "variables.a"}], metadata={"position": {"x": 0, "y": 0}},
    )


@pytest.mark.django_db
def test_changing_mode_without_its_permission_is_denied(client_with_key_value_tables, graph, table):
    node = KeyValueNode.objects.create(
        graph=graph, node_name="p", key_value_table=table, mode="read",
        entries=[{"key": "k", "value": "variables.a"}],
    )
    # The payload omits the table: the node's saved table is still the one checked.
    payload = {
        "save_version": graph.save_version,
        "key_value_node_list": [
            {"id": node.id, "graph": graph.id, "mode": "delete", "entries": [{"key": "x"}]}
        ],
    }
    response = client_with_key_value_tables(R).post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert error_codes(response.data) == ["key_value_mode_denied"]
    node.refresh_from_db()
    assert node.mode == "read"
    assert node.entries == [{"key": "k", "value": "variables.a"}]


@pytest.mark.django_db
@pytest.mark.parametrize("sends_configuration", [True, False])
def test_viewer_may_rename_and_move_a_write_node_it_cannot_configure(
    client_with_key_value_tables, graph, table, admin_write_node, sends_configuration
):
    node_payload = {
        "id": admin_write_node.id,
        "graph": graph.id,
        "node_name": "renamed",
        "metadata": {"position": {"x": 40, "y": 80}},
    }
    if sends_configuration:
        node_payload |= {
            "key_value_table": table.id,
            "mode": "write",
            "entries": [{"key": "k", "value": "variables.a"}],
        }
    payload = {"save_version": graph.save_version, "key_value_node_list": [node_payload]}

    response = client_with_key_value_tables(R).post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    admin_write_node.refresh_from_db()
    assert admin_write_node.node_name == "renamed"
    assert admin_write_node.metadata == {"position": {"x": 40, "y": 80}}
    assert admin_write_node.key_value_table_id == table.id
    assert admin_write_node.mode == "write"


@pytest.mark.django_db
def test_viewer_may_not_edit_entries_of_a_write_node(
    client_with_key_value_tables, graph, table, admin_write_node
):
    node_payload = {
        "id": admin_write_node.id,
        "graph": graph.id,
        "key_value_table": table.id,
        "mode": "write",
        "entries": [{"key": "other", "value": "variables.a"}],
    }
    payload = {"save_version": graph.save_version, "key_value_node_list": [node_payload]}

    response = client_with_key_value_tables(R).post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert response.data["errors"][0]["code"] == "key_value_mode_denied"
    admin_write_node.refresh_from_db()
    assert admin_write_node.entries == [{"key": "k", "value": "variables.a"}]


@pytest.mark.django_db
def test_mode_change_validates_stored_entries(auth_client, graph, table):
    node = KeyValueNode.objects.create(
        graph=graph, node_name="p", key_value_table=table, mode="read",
        entries=[{"key": "k", "value": "variables.a"}],
    )
    payload = {
        "save_version": graph.save_version,
        "key_value_node_list": [{"id": node.id, "graph": graph.id, "mode": "delete"}],
    }
    response = auth_client.post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    node.refresh_from_db()
    assert node.mode == "read"


def _save_entries(client, graph, table, mode, entries):
    payload = {
        "save_version": graph.save_version,
        "key_value_node_list": [_node_payload(graph, table, mode=mode, entries=entries)],
    }
    return client.post(_save_url(graph.id), payload, format="json")


@pytest.mark.django_db
@pytest.mark.parametrize(
    "mode, entries",
    [
        ("read", [{"key": "k"}]),  # missing value
        ("write", [{"key": "k", "value": "user.name"}]),  # not a state path
        ("read", [{"key": "k", "value": "variables"}]),  # bare root
        ("read", [{"key": "k", "value": "variables.a", "alias": "a"}]),  # alias is gone
        ("write", [{"key": "k", "value": "variables.a..b"}]),  # empty segment
        ("write", [{"key": "k", "value": "variables[0]"}]),  # state root is not a list
        ("read", [{"key": "k", "value": "variables.tags[01]"}]),  # bad index
        ("read", [{"key": "k", "value": "variables.naïve"}]),  # non-ASCII name
        ("read", [{"key": "k", "value": "variables._properties"}]),  # private name
        ("write", [{"key": "k", "value": "variables.cart.items"}]),  # built-in method name
        ("write", [{"key": "k", "value": "variables.cart.items|0"}]),  # same, behind a default
        ("read", [{"key": "k", "value": "variables.a|0"}]),  # read target takes no default
        ("delete", [{"key": ""}]),  # empty key
        ("delete", [{"key": "k", "value": "variables.x"}]),  # unknown field for mode
        ("read", {"key": "k", "value": "variables.a"}),  # not a list
    ],
)
def test_invalid_entries_are_rejected(auth_client, graph, table, mode, entries):
    response = _save_entries(auth_client, graph, table, mode, entries)

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert not KeyValueNode.objects.filter(graph=graph).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "mode, entries",
    [
        # Read: two keys into one variable, compared after stripping.
        ("read", [{"key": "k1", "value": "variables.my_var"}, {"key": "k2", "value": " variables.my_var "}]),
        # Read: one target inside another, either way round.
        ("read", [{"key": "k1", "value": "variables.user"}, {"key": "k2", "value": "variables.user.name"}]),
        ("read", [{"key": "k1", "value": "variables.user[0]"}, {"key": "k2", "value": "variables.user"}]),
        # Write: the same key twice.
        ("write", [{"key": "k_{variables.id}", "value": "variables.a"}, {"key": "k_{variables.id}", "value": "variables.c"}]),
    ],
    ids=["read-same-variable", "read-target-inside", "read-target-contains", "write-same-key"],
)
def test_conflicting_entries_are_rejected(auth_client, graph, table, mode, entries):
    response = _save_entries(auth_client, graph, table, mode, entries)

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert not KeyValueNode.objects.filter(graph=graph).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "mode, entries, stored",
    [
        (
            "write",
            [{"key": "k1", "value": "  variables.x|0  "}, {"key": "k2", "value": "variables.a[10]"}],
            [{"key": "k1", "value": "variables.x|0"}, {"key": "k2", "value": "variables.a[10]"}],
        ),
        (
            "read",
            [{"key": "k1", "value": "  variables.a  "}, {"key": "k2", "value": "variables.b[0]"}],
            [{"key": "k1", "value": "variables.a"}, {"key": "k2", "value": "variables.b[0]"}],
        ),
        # One key may be read into two variables.
        (
            "read",
            [{"key": "k", "value": "variables.a"}, {"key": "k", "value": "variables.b"}],
            [{"key": "k", "value": "variables.a"}, {"key": "k", "value": "variables.b"}],
        ),
        # Targets that share only a name prefix do not nest.
        (
            "read",
            [{"key": "k1", "value": "variables.user"}, {"key": "k2", "value": "variables.username"}],
            [{"key": "k1", "value": "variables.user"}, {"key": "k2", "value": "variables.username"}],
        ),
        # One source may feed several keys, nested or with a default.
        (
            "write",
            [
                {"key": "k1", "value": "variables.user"},
                {"key": "k2", "value": "variables.user.id"},
                {"key": "k3", "value": " variables.user|1 "},
            ],
            [
                {"key": "k1", "value": "variables.user"},
                {"key": "k2", "value": "variables.user.id"},
                {"key": "k3", "value": "variables.user|1"},
            ],
        ),
    ],
    ids=["write-stripped", "read-stripped", "read-one-key-twice", "read-name-prefix", "write-shared-source"],
)
def test_valid_entries_are_saved_stripped(auth_client, graph, table, mode, entries, stored):
    response = _save_entries(auth_client, graph, table, mode, entries)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert KeyValueNode.objects.get(graph=graph).entries == stored


# Keep identical to the template parity table in the frontend key-value-node.helpers.spec.ts.
VALID_KEY_TEMPLATES = [
    "k",
    "_",
    "_private",
    "User_1",
    "profile_{variables.user.id}",
    "{variables.id}",
    "{variables.id}_x",
    "{variables.a}{variables.b}",
    "p_{ variables.user.id }",
    "a" * 512,
]
INVALID_KEY_TEMPLATES = [
    "1abc",
    "9_{variables.id}",
    "user-id",
    "user id",
    "k ",
    " k",
    "user.name",
    "naïve",
    "k\n",
    "a" * 513,
    "profile_{}",
    "profile_{variables.x",
    "{{variables.x}}",
    "profile_{user.id}",
    "profile_{variables._x}",
    "profile_{variables.items}",
]


def _entry_with_key(mode: str, key: str) -> dict:
    return {"key": key} if mode == "delete" else {"key": key, "value": "variables.customer"}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "key, accepted",
    [(key, True) for key in VALID_KEY_TEMPLATES] + [(key, False) for key in INVALID_KEY_TEMPLATES],
)
def test_key_templates(auth_client, graph, table, key, accepted):
    response = _save_entries(auth_client, graph, table, "write", [_entry_with_key("write", key)])

    if accepted:
        assert response.status_code == status.HTTP_200_OK, response.content
        assert KeyValueNode.objects.get(graph=graph).entries[0]["key"] == key
    else:
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert not KeyValueNode.objects.filter(graph=graph).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("mode", ["read", "delete"])
def test_key_template_rules_apply_in_read_and_delete(auth_client, graph, table, mode):
    response = _save_entries(auth_client, graph, table, mode, [_entry_with_key(mode, "user-id")])

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert not KeyValueNode.objects.filter(graph=graph).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("count, expected_status", [(500, 200), (501, 400)])
def test_a_node_holds_at_most_500_entries(auth_client, graph, table, count, expected_status):
    entries = [{"key": f"k{index}", "value": f"variables.v{index}"} for index in range(count)]

    response = _save_entries(auth_client, graph, table, "write", entries)

    assert response.status_code == expected_status, response.content
    assert KeyValueNode.objects.filter(graph=graph).count() == (1 if count == 500 else 0)


@pytest.mark.django_db
def test_delete_node_through_bulk_save(auth_client, graph, table):
    node = KeyValueNode.objects.create(graph=graph, node_name="p", key_value_table=table)
    payload = {"save_version": graph.save_version, "deleted": {"key_value_node_ids": [node.id]}}
    response = auth_client.post(_save_url(graph.id), payload, format="json")
    assert response.status_code == status.HTTP_200_OK, response.content
    assert not KeyValueNode.objects.filter(id=node.id).exists()
