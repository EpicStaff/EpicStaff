"""Custom python tools: CRUD, validation, per-tool configs and surface connections, org isolation.

Why: a tool is code that runs in the sandbox with the caller's settings, so what the API accepts
(entrypoint, description, secrets the code reads, connection settings) decides what can reach a
run. The runs themselves are in test_python_tools.py; this file never starts a session.

Facts the tests rest on (src/django_app/tables/serializers/model_serializers/python_serializers.py,
agents/validators/surface_validator.py):
- a config write must carry `name` and `tool` (a PATCH of only `configuration` is a 400), so it is
  replaced with a PUT;
- a tool name is unique per organization, a description is sanitized (control characters stripped,
  at most 1024 characters) and must keep visible text, an entrypoint must be a Python name, the
  timeout at least 3 seconds, and code that calls `get_secret("<name>")` needs that secret in
  `python_code.secret_ids`;
- the API does not parse the code: a tool whose code does not compile is stored and fails when run;
- a surface connection may only set the tool's `user_input` / `mixed` variables, must set every
  required one that has no default, may not be both connected and denied, and an agent-visible
  name is unique on the surface; a failure is a 400 `surface_invalid`;
- an update of a tool that makes a setting required which a connection does not set is a 409
  `tool_update_breaks_connections` unless `?confirm_broken_connections=true`.
"""

import pytest

from helpers.api import ApiClient, assert_error, assert_field_error, page_results
from helpers.bootstrap import unique_suffix
from helpers.python_tools import (
    SETTINGS_TOOL_CODE,
    SETTINGS_VARIABLES,
    connection,
    create_python_tool,
    create_surface,
    python_tool_body,
    secret_marker,
)
from helpers.redaction import register_secret

TOOL_PATH = "/api/python-code-tool/"
CONFIG_PATH = "/api/python-code-tool-configs/"
MAX_DESCRIPTION_CHARS = 1024
NESTED_SETTING = {
    "name": "options",
    "type": "object",
    "description": "A nested setting.",
    "input_type": "user_input",
    "required": False,
    "properties": {"key": {"type": "string", "description": "A key."}},
}


def tool_path(tool: dict) -> str:
    return f"{TOOL_PATH}{tool['id']}/"


def find_tool(client: ApiClient, name: str) -> list[dict]:
    return page_results(client.get(TOOL_PATH, params={"name": name}).json())


# Create, read, update, delete


def test_tool_is_created_and_read_back(tools_client: ApiClient) -> None:
    body = python_tool_body(description="Reads back what it was created with.")
    created = tools_client.post(TOOL_PATH, json=body, expect=201).json()
    assert created["name"] == body["name"]
    assert created["description"] == body["description"]
    assert created["built_in"] is False
    assert created["labels"] == []
    assert created["variables"] == body["variables"]
    assert created["python_code"]["code"] == body["python_code"]["code"]
    assert created["python_code"]["entrypoint"] == "main"
    assert created["python_code"]["secrets"] == []
    retrieved = tools_client.get(tool_path(created)).json()
    assert retrieved["id"] == created["id"]
    assert retrieved["python_code"]["code"] == body["python_code"]["code"]
    assert [tool["id"] for tool in find_tool(tools_client, body["name"])] == [created["id"]]


def test_tool_is_updated_in_place(tools_client: ApiClient) -> None:
    tool = create_python_tool(tools_client)
    new_code = 'def run(x):\n    return "changed"'
    updated = tools_client.patch(
        tool_path(tool),
        json={
            "description": "A new description.",
            "python_code": {"code": new_code, "entrypoint": "run"},
        },
    ).json()
    assert updated["id"] == tool["id"]
    assert updated["name"] == tool["name"]
    assert updated["description"] == "A new description."
    assert updated["python_code"]["code"] == new_code
    assert updated["python_code"]["entrypoint"] == "run"
    assert tools_client.get(tool_path(tool)).json()["python_code"]["code"] == new_code


def test_description_is_sanitized_on_write(tools_client: ApiClient) -> None:
    long_description = "ab" * MAX_DESCRIPTION_CHARS
    created = create_python_tool(tools_client, description=f"  Echo\x1b[2J\x07 text.  {long_description}")
    stored = created["description"]
    assert stored.startswith("Echo[2J text.")
    assert all(ord(character) >= 0x20 and ord(character) != 0x7F for character in stored)
    assert len(stored) == MAX_DESCRIPTION_CHARS


def test_tool_is_deleted(tools_client: ApiClient) -> None:
    tool = create_python_tool(tools_client)
    tools_client.delete(tool_path(tool), expect=204)
    assert_error(tools_client.get(tool_path(tool), expect=None), 404, "not_found")
    assert find_tool(tools_client, tool["name"]) == []
    assert_error(tools_client.delete(tool_path(tool), expect=None), 404, "not_found")


def test_tools_are_deleted_in_bulk(tools_client: ApiClient) -> None:
    tools = [create_python_tool(tools_client) for _ in range(2)]
    ids = [tool["id"] for tool in tools]
    body = tools_client.post(f"{TOOL_PATH}bulk-delete/", json={"ids": ids}).json()
    assert body["deleted"] == 2
    for tool in tools:
        assert_error(tools_client.get(tool_path(tool), expect=None), 404, "not_found")


def test_a_built_in_tool_cannot_be_deleted(tools_client: ApiClient) -> None:
    built_in = [
        tool
        for tool in page_results(tools_client.get(TOOL_PATH, params={"limit": 1000}).json())
        if tool["built_in"]
    ]
    if not built_in:
        pytest.skip("this stack has no built-in tools")
    response = tools_client.delete(tool_path(built_in[0]), expect=None)
    assert response.status_code == 400, response.text


# Validation


def test_name_is_unique_in_the_organization(tools_client: ApiClient) -> None:
    tool = create_python_tool(tools_client)
    response = tools_client.post(TOOL_PATH, json=python_tool_body(name=tool["name"]), expect=None)
    assert_field_error(response, 400, "name", "unique")


@pytest.mark.parametrize("entrypoint", ["not-a-name", "1main", "class"], ids=["dash", "digit", "keyword"])
def test_entrypoint_must_be_a_python_name(tools_client: ApiClient, entrypoint: str) -> None:
    response = tools_client.post(TOOL_PATH, json=python_tool_body(entrypoint=entrypoint), expect=None)
    assert_field_error(response, 400, "python_code.entrypoint", "invalid")


def test_execution_timeout_below_the_minimum_is_refused(tools_client: ApiClient) -> None:
    body = python_tool_body()
    body["python_code"]["execution_timeout"] = 1
    assert_field_error(tools_client.post(TOOL_PATH, json=body, expect=None), 400, "python_code.execution_timeout", "invalid")


@pytest.mark.parametrize(
    ("description", "code"), [("", "blank"), ("\x01\x02\x1b", "invalid")], ids=["empty", "only_control_characters"]
)
def test_description_needs_visible_text(tools_client: ApiClient, description: str, code: str) -> None:
    response = tools_client.post(TOOL_PATH, json=python_tool_body(description=description), expect=None)
    assert_field_error(response, 400, "description", code)


def test_python_code_is_required(tools_client: ApiClient) -> None:
    body = python_tool_body()
    del body["python_code"]
    assert_field_error(tools_client.post(TOOL_PATH, json=body, expect=None), 400, "python_code", "required")


def test_code_reading_an_undeclared_secret_is_refused(tools_client: ApiClient) -> None:
    code = 'def main():\n    return get_secret("e2e_undeclared_secret")\n'
    response = tools_client.post(TOOL_PATH, json=python_tool_body(code=code, variables=[]), expect=None)
    error = assert_field_error(response, 400, "python_code.secret_ids", "invalid")
    assert "e2e_undeclared_secret" in error["detail"]


def test_declared_secret_is_linked_by_name_never_by_value(tools_client: ApiClient) -> None:
    value = register_secret(f"e2e-declared-{unique_suffix()}{unique_suffix()}")
    name = f"e2e_declared_{unique_suffix()}"
    secret = tools_client.post("/api/secrets/", json={"name": name, "value": value}, expect=201).json()
    code = f'def main():\n    return get_secret("{name}")\n'
    response = tools_client.post(
        TOOL_PATH, json=python_tool_body(code=code, variables=[], secret_ids=[secret["id"]]), expect=201
    )
    assert value not in response.text
    assert response.json()["python_code"]["secrets"] == [{"id": secret["id"], "name": name}]


def test_a_label_of_another_organization_is_refused(
    tools_client: ApiClient, other_org_superadmin_client: ApiClient
) -> None:
    foreign_label = other_org_superadmin_client.post(
        "/api/tool-labels/", json={"name": f"e2e-foreign-{unique_suffix()}"}, expect=201
    ).json()
    response = tools_client.post(
        TOOL_PATH, json=python_tool_body(labels=[foreign_label["id"]]), expect=None
    )
    assert_field_error(response, 400, "labels", "does_not_exist")


# Per-tool configurations


@pytest.fixture(scope="module")
def configurable_tool(tools_client: ApiClient) -> dict:
    return create_python_tool(tools_client, code=SETTINGS_TOOL_CODE, variables=SETTINGS_VARIABLES)


def config_body(tool: dict, **configuration: object) -> dict:
    return {"name": f"e2e-config-{unique_suffix()}", "tool": tool["id"], "configuration": configuration}


def test_config_is_created_read_updated_and_deleted(tools_client: ApiClient, configurable_tool: dict) -> None:
    created = tools_client.post(
        CONFIG_PATH, json=config_body(configurable_tool, prefix="one", token="two"), expect=201
    ).json()
    # Only the tool's user-set variables are kept; the agent's argument `x` is not a setting.
    assert created["configuration"] == {"prefix": "one", "token": "two"}
    path = f"{CONFIG_PATH}{created['id']}/"
    assert tools_client.get(path).json()["tool"] == configurable_tool["id"]
    listed = page_results(tools_client.get(CONFIG_PATH, params={"tool": configurable_tool["id"]}).json())
    assert created["id"] in {config["id"] for config in listed}
    # A PUT, not a PATCH: the serializer asks for `name` and `tool` on every write.
    replacement = {"name": created["name"], "tool": configurable_tool["id"]}
    updated = tools_client.put(
        path, json={**replacement, "configuration": {"prefix": "changed", "token": "two"}}
    ).json()
    assert updated["configuration"]["prefix"] == "changed"
    tools_client.delete(path, expect=204)
    assert_error(tools_client.get(path, expect=None), 404, "not_found")


def test_config_values_are_cast_to_the_declared_type(tools_client: ApiClient, configurable_tool: dict) -> None:
    created = tools_client.post(
        CONFIG_PATH, json=config_body(configurable_tool, prefix=5, token="two"), expect=201
    ).json()
    assert created["configuration"]["prefix"] == "5"


def test_config_must_set_every_required_variable(tools_client: ApiClient, configurable_tool: dict) -> None:
    response = tools_client.post(CONFIG_PATH, json=config_body(configurable_tool, prefix="only"), expect=None)
    # The config validator names no field and gives DRF's generic code: only its text names the variable.
    error = assert_error(response, 400, "error")
    assert "'token' is required" in error["detail"]


def test_config_cannot_set_a_variable_the_agent_fills(tools_client: ApiClient, configurable_tool: dict) -> None:
    response = tools_client.post(
        CONFIG_PATH, json=config_body(configurable_tool, prefix="p", token="t", x=1), expect=None
    )
    error = assert_error(response, 400, "error")
    assert "'x' is set by the agent" in error["detail"]


def test_config_name_is_unique_per_tool(tools_client: ApiClient, configurable_tool: dict) -> None:
    body = config_body(configurable_tool, prefix="p", token="t")
    tools_client.post(CONFIG_PATH, json=body, expect=201)
    assert_error(tools_client.post(CONFIG_PATH, json=body, expect=None), 400, "unique")


# Surface connections


@pytest.fixture(scope="module")
def connectable_tool(tools_client: ApiClient) -> dict:
    variables = [*SETTINGS_VARIABLES, NESTED_SETTING]
    return create_python_tool(tools_client, code=SETTINGS_TOOL_CODE, variables=variables)


def post_surface(client: ApiClient, python_tools: list[dict]):
    return client.post(
        "/api/surfaces/",
        json={"name": f"e2e-connections-{unique_suffix()}", "python_tools": python_tools},
        expect=None,
    )


def assert_connection_refused(response, attr: str, expected_text: str) -> None:
    """A surface refusal naming the connection's field; `expected_text` tells which rule refused it."""
    error = assert_field_error(response, 400, attr, "surface_invalid")
    assert expected_text in error["detail"], error


def test_a_tool_can_be_connected_twice_under_different_names(tools_client: ApiClient, connectable_tool: dict) -> None:
    suffix = unique_suffix()
    surface = create_surface(
        tools_client,
        python_tools=[
            connection(connectable_tool["id"], name=f"first_{suffix}", settings={"prefix": "a", "token": "b"}),
            connection(
                connectable_tool["id"],
                name=f"second_{suffix}",
                description="Second.",
                settings={"prefix": "c", "token": "d"},
            ),
        ],
    )
    by_name = {entry["name"]: entry for entry in surface["python_tools"]}
    assert set(by_name) == {f"first_{suffix}", f"second_{suffix}"}
    assert by_name[f"second_{suffix}"]["description"] == "Second."
    assert by_name[f"second_{suffix}"]["settings"] == {"prefix": "c", "token": "d"}
    assert {entry["python_tool"] for entry in surface["python_tools"]} == {connectable_tool["id"]}
    assert len({entry["id"] for entry in surface["python_tools"]}) == 2


def test_two_connections_cannot_share_the_name_the_agent_sees(tools_client: ApiClient, connectable_tool: dict) -> None:
    settings = {"prefix": "a", "token": "b"}
    response = post_surface(
        tools_client,
        [connection(connectable_tool["id"], settings=settings), connection(connectable_tool["id"], settings=settings)],
    )
    assert_connection_refused(response, "python_tools.1.name", "the same tool name")


def test_connection_cannot_set_an_unknown_variable(tools_client: ApiClient, connectable_tool: dict) -> None:
    settings = {"prefix": "a", "token": "b", "unknown": 1}
    response = post_surface(tools_client, [connection(connectable_tool["id"], settings=settings)])
    assert_connection_refused(response, "python_tools.0.settings", "Not user-set variables")


def test_connection_cannot_set_the_agents_argument(tools_client: ApiClient, connectable_tool: dict) -> None:
    settings = {"prefix": "a", "token": "b", "x": 1}
    response = post_surface(tools_client, [connection(connectable_tool["id"], settings=settings)])
    assert_connection_refused(response, "python_tools.0.settings", "Not user-set variables")


def test_connection_must_set_every_required_variable(tools_client: ApiClient, connectable_tool: dict) -> None:
    response = post_surface(tools_client, [connection(connectable_tool["id"], settings={"prefix": "a"})])
    assert_connection_refused(response, "python_tools.0.settings", "Required and not set")


def test_secret_marker_is_refused_inside_a_nested_setting(tools_client: ApiClient, connectable_tool: dict) -> None:
    settings = {"prefix": "a", "token": "b", "options": {"key": secret_marker("e2e_any_secret")}}
    response = post_surface(tools_client, [connection(connectable_tool["id"], settings=settings)])
    assert_connection_refused(response, "python_tools.0.settings", "top-level string setting")


def test_denied_connection_carries_no_configuration(tools_client: ApiClient, connectable_tool: dict) -> None:
    response = post_surface(
        tools_client, [connection(connectable_tool["id"], mode="deny", settings={"prefix": "a", "token": "b"})]
    )
    assert_connection_refused(response, "python_tools.0.settings", "A denied tool has no connection to configure")


def test_a_tool_is_not_both_connected_and_denied(tools_client: ApiClient, connectable_tool: dict) -> None:
    allowed = connection(connectable_tool["id"], name="allowed_one", settings={"prefix": "a", "token": "b"})
    denied = connection(connectable_tool["id"], mode="deny")
    assert_connection_refused(post_surface(tools_client, [allowed, denied]), "python_tools.1.mode", "both connects and denies")


def test_surface_update_keeps_a_connection_by_id_and_drops_the_omitted(
    tools_client: ApiClient, connectable_tool: dict
) -> None:
    suffix = unique_suffix()
    surface = create_surface(
        tools_client,
        python_tools=[
            connection(connectable_tool["id"], name=f"keep_{suffix}", settings={"prefix": "a", "token": "b"}),
            connection(connectable_tool["id"], name=f"drop_{suffix}", settings={"prefix": "c", "token": "d"}),
        ],
    )
    [kept] = [entry for entry in surface["python_tools"] if entry["name"] == f"keep_{suffix}"]
    patched = tools_client.patch(
        f"/api/surfaces/{surface['id']}/",
        json={
            "python_tools": [
                connection(
                    connectable_tool["id"],
                    name=f"keep_{suffix}",
                    settings={"prefix": "new", "token": "b"},
                    connection_id=kept["id"],
                )
            ]
        },
    ).json()
    [entry] = patched["python_tools"]
    assert entry["id"] == kept["id"]
    assert entry["settings"]["prefix"] == "new"


def test_tool_update_that_breaks_a_connection_needs_confirmation(tools_client: ApiClient) -> None:
    tool = create_python_tool(tools_client, code=SETTINGS_TOOL_CODE, variables=SETTINGS_VARIABLES)
    suffix = unique_suffix()
    surface = create_surface(
        tools_client,
        name=f"e2e-breaking-{suffix}",
        python_tools=[
            connection(tool["id"], name=f"live_{suffix}", settings={"prefix": "a", "token": "b"}),
        ],
    )
    region = {
        "name": "region",
        "type": "string",
        "description": "A newly required setting.",
        "input_type": "user_input",
        "required": True,
    }
    new_variables = [*SETTINGS_VARIABLES, region]
    refused = tools_client.patch(tool_path(tool), json={"variables": new_variables}, expect=None)
    error = assert_error(refused, 409, "tool_update_breaks_connections")
    [broken] = error["context"]["broken_connections"]
    assert broken["surface"] == surface["name"]
    assert broken["connection"] == f"live_{suffix}"
    assert broken["missing_settings"] == ["region"]
    assert tools_client.get(tool_path(tool)).json()["variables"] == SETTINGS_VARIABLES
    confirmed = tools_client.patch(
        tool_path(tool), json={"variables": new_variables}, params={"confirm_broken_connections": "true"}
    ).json()
    assert [variable["name"] for variable in confirmed["variables"]] == ["x", "prefix", "token", "region"]


# Organization isolation


@pytest.fixture(scope="module")
def foreign_tool(other_org_superadmin_client: ApiClient) -> dict:
    return create_python_tool(other_org_superadmin_client)


def test_other_organizations_tool_is_not_visible(tools_client: ApiClient, foreign_tool: dict) -> None:
    path = tool_path(foreign_tool)
    assert_error(tools_client.get(path, expect=None), 404, "not_found")
    assert_error(tools_client.patch(path, json={"description": "stolen"}, expect=None), 404, "not_found")
    assert_error(tools_client.delete(path, expect=None), 404, "not_found")
    assert find_tool(tools_client, foreign_tool["name"]) == []


def test_other_organizations_tool_cannot_be_connected(tools_client: ApiClient, foreign_tool: dict) -> None:
    assert_field_error(
        post_surface(tools_client, [connection(foreign_tool["id"])]), 400, "python_tools.0.python_tool", "does_not_exist"
    )


def test_other_organization_does_not_see_the_tool_or_its_config(
    tools_client: ApiClient, other_org_superadmin_client: ApiClient, configurable_tool: dict
) -> None:
    created = tools_client.post(
        CONFIG_PATH, json=config_body(configurable_tool, prefix="p", token="t"), expect=201
    ).json()
    assert_error(other_org_superadmin_client.get(tool_path(configurable_tool), expect=None), 404, "not_found")
    config_path = f"{CONFIG_PATH}{created['id']}/"
    assert_error(other_org_superadmin_client.get(config_path, expect=None), 404, "not_found")
    assert_error(other_org_superadmin_client.delete(config_path, expect=None), 404, "not_found")
    foreign_config = other_org_superadmin_client.post(
        CONFIG_PATH, json=config_body(configurable_tool, prefix="p", token="t"), expect=None
    )
    assert_field_error(foreign_config, 400, "tool", "does_not_exist")
