"""Copy an agent: what is shared with the source, what is cloned, and the copy's name.

Contract (src/django_app/agents/services/agent_definition_copy_service.py, `POST
/api/agent-definitions/<id>/copy/` -> 201 with the new agent):
- settings (description, instructions, limits) are copied; the LLM config, the agent's labels
  and every tool are re-linked (the same rows, never cloned, so no code or secret is duplicated);
- a shared surface the agent defaults to is re-linked, with its place;
- every surface the agent owns is cloned for the copy (its content too: a python tool connection is
  a new row, with the same name, description and settings, pointing at the same tool; it has no
  labels, as only shared surfaces carry them) and the copy's default-surface row points at the
  clone, with the same place;
- names: the copy is `<name> #N` with the lowest free N from 2 (the source keeps the plain name,
  so the first copy is `#2`, the next `#3`; copying a copy continues the same numbering), each
  cloned surface is numbered the same way, and an explicit `name` in the body (trimmed) is used
  as it is while free. The source is never changed;
- copying an agent that owns surfaces also needs `create` on surfaces (403 without it, before
  anything is written); copying one that owns none needs only `create` on agents.
"""

import pytest

from fixtures.accounts import role_jwt_client
from helpers.api import ApiClient, assert_error, assert_field_error, page_results
from helpers.bootstrap import unique_suffix
from helpers.python_tools import connection, create_python_tool, create_surface

AGENTS = "/api/agent-definitions/"
OWNED_CONNECTION_NAME = "owned_conn"
OWNED_DESCRIPTION = "How the owned surface words the tool."
OWNED_INSTRUCTIONS = "Instructions of the owned surface."
AGENT_DESCRIPTION = "An agent that is copied."
AGENT_INSTRUCTION_LIST = [{"name": "main", "content": "Copy me."}]
AGENT_ONLY_PERMISSIONS = [
    {"resource_type": "agents", "actions": ["create", "read"]},
    {"resource_type": "surfaces", "actions": ["read"]},
]


def default_surface_entries(agent: dict) -> set[tuple[int, str]]:
    return {(entry["surface"], entry["place"]) for entry in agent["default_surfaces"]}


def copy_agent(client: ApiClient, agent: dict, **body: object):
    return client.post(f"{AGENTS}{agent['id']}/copy/", json=body, expect=None)


@pytest.fixture(scope="module")
def tool(tools_client: ApiClient) -> dict:
    return create_python_tool(tools_client)


@pytest.fixture(scope="module")
def label(tools_client: ApiClient) -> dict:
    body = {"name": f"e2e-copy-label-{unique_suffix()}"}
    return tools_client.post("/api/agent-labels/", json=body, expect=201).json()


@pytest.fixture(scope="module")
def shared_surface(tools_client: ApiClient, tool: dict) -> dict:
    return create_surface(
        tools_client,
        python_tools=[connection(tool["id"], name="shared_conn", description="Shared connection.")],
    )


@pytest.fixture(scope="module")
def source_agent(tools_client: ApiClient, e2e_llm_config: dict, label: dict, shared_surface: dict, tool: dict) -> dict:
    """An agent with a label, on the mock LLM config, with a shared default surface and an owned one."""
    agent = tools_client.post(
        AGENTS,
        json={
            "name": f"e2e-copy-source-{unique_suffix()}",
            "description": AGENT_DESCRIPTION,
            "instruction_list": AGENT_INSTRUCTION_LIST,
            "llm_config": e2e_llm_config["id"],
            "max_execution_time": 120,
            "labels": [label["id"]],
        },
        expect=201,
    ).json()
    owned = create_surface(
        tools_client,
        owner_agent=agent["id"],
        instructions=OWNED_INSTRUCTIONS,
        python_tools=[
            connection(tool["id"], name=OWNED_CONNECTION_NAME, description=OWNED_DESCRIPTION),
        ],
    )
    return tools_client.patch(
        f"{AGENTS}{agent['id']}/",
        json={
            "default_surfaces": [
                {"surface": shared_surface["id"], "place": "flow"},
                {"surface": owned["id"], "place": "chat"},
            ]
        },
    ).json()


@pytest.fixture(scope="module")
def owned_surface(tools_client: ApiClient, source_agent: dict, shared_surface: dict) -> dict:
    [owned_id] = [
        entry["surface"] for entry in source_agent["default_surfaces"] if entry["surface"] != shared_surface["id"]
    ]
    return tools_client.get(f"/api/surfaces/{owned_id}/").json()


@pytest.fixture(scope="module")
def first_copy(tools_client: ApiClient, source_agent: dict, owned_surface: dict) -> dict:
    response = copy_agent(tools_client, source_agent)
    assert response.status_code == 201, response.text
    return response.json()


# Naming


def test_first_copy_is_numbered_2_and_the_next_3(tools_client: ApiClient, source_agent: dict, first_copy: dict) -> None:
    assert first_copy["name"] == f"{source_agent['name']} #2"
    second = copy_agent(tools_client, source_agent).json()
    assert second["name"] == f"{source_agent['name']} #3"
    assert len({source_agent["id"], first_copy["id"], second["id"]}) == 3


def test_copy_of_a_copy_continues_the_numbering(tools_client: ApiClient, source_agent: dict, first_copy: dict) -> None:
    assert first_copy["name"] == f"{source_agent['name']} #2"
    taken_before = {
        agent["name"]
        for agent in page_results(tools_client.get(AGENTS, params={"limit": 1000}).json())
        if agent["name"].startswith(source_agent["name"])
    }
    of_a_copy = copy_agent(tools_client, first_copy).json()
    # The suffix is replaced, not appended: the next free number of the same name.
    assert of_a_copy["name"].startswith(f"{source_agent['name']} #")
    assert of_a_copy["name"].count("#") == 1
    assert of_a_copy["name"] not in taken_before


def test_an_explicit_name_is_trimmed_and_numbered_only_when_taken(
    tools_client: ApiClient, source_agent: dict, first_copy: dict
) -> None:
    name = f"e2e-copy-named-{unique_suffix()}"
    first = copy_agent(tools_client, source_agent, name=f"  {name}  ").json()
    assert first["name"] == name
    second = copy_agent(tools_client, source_agent, name=name).json()
    assert second["name"] == f"{name} #2"


@pytest.mark.parametrize(("name", "code"), [(123, "invalid"), ("x" * 256, "max_length")], ids=["number", "too_long"])
def test_a_malformed_name_is_refused(tools_client: ApiClient, source_agent: dict, name: object, code: str) -> None:
    assert_field_error(copy_agent(tools_client, source_agent, name=name), 400, "name", code)


# Re-linked and cloned


def test_settings_are_copied_and_the_config_and_labels_are_relinked(
    source_agent: dict, first_copy: dict, e2e_llm_config: dict, label: dict
) -> None:
    assert first_copy["id"] != source_agent["id"]
    assert first_copy["description"] == AGENT_DESCRIPTION
    assert first_copy["instruction_list"] == AGENT_INSTRUCTION_LIST
    assert first_copy["max_execution_time"] == 120
    assert first_copy["llm_config"] == e2e_llm_config["id"]
    assert first_copy["labels"] == [label["id"]]


def test_shared_surface_is_relinked_and_the_owned_one_is_cloned(
    tools_client: ApiClient, source_agent: dict, first_copy: dict, shared_surface: dict, owned_surface: dict
) -> None:
    source_entries = default_surface_entries(source_agent)
    copy_entries = default_surface_entries(first_copy)
    assert (shared_surface["id"], "flow") in copy_entries
    [(clone_id, clone_place)] = [entry for entry in copy_entries if entry[0] != shared_surface["id"]]
    assert clone_id != owned_surface["id"]
    assert clone_place == "chat"
    assert (owned_surface["id"], "chat") in source_entries
    clone = tools_client.get(f"/api/surfaces/{clone_id}/").json()
    assert clone["owner_agent"] == first_copy["id"]
    assert clone["name"] == f"{owned_surface['name']} #2"
    assert clone["instructions"] == OWNED_INSTRUCTIONS
    assert clone["labels"] == []
    assert tools_client.get(f"/api/surfaces/{shared_surface['id']}/").json()["owner_agent"] is None


def test_cloned_connection_is_a_new_row_on_the_same_tool(
    tools_client: ApiClient, first_copy: dict, owned_surface: dict, shared_surface: dict, tool: dict
) -> None:
    [clone_id] = [entry[0] for entry in default_surface_entries(first_copy) if entry[0] != shared_surface["id"]]
    [cloned] = tools_client.get(f"/api/surfaces/{clone_id}/").json()["python_tools"]
    [original] = owned_surface["python_tools"]
    assert cloned["id"] != original["id"]
    assert cloned["python_tool"] == original["python_tool"] == tool["id"]
    assert cloned["name"] == OWNED_CONNECTION_NAME
    assert cloned["description"] == OWNED_DESCRIPTION
    # No tool was cloned: the tool is still the only one with its name.
    tools = page_results(tools_client.get("/api/python-code-tool/", params={"name": tool["name"]}).json())
    assert [item["id"] for item in tools] == [tool["id"]]


def test_the_source_is_unchanged(
    tools_client: ApiClient, source_agent: dict, first_copy: dict, owned_surface: dict, shared_surface: dict
) -> None:
    source = tools_client.get(f"{AGENTS}{source_agent['id']}/").json()
    assert source["name"] == source_agent["name"]
    assert default_surface_entries(source) == {(shared_surface["id"], "flow"), (owned_surface["id"], "chat")}
    assert tools_client.get(f"/api/surfaces/{owned_surface['id']}/").json()["owner_agent"] == source_agent["id"]


# Permissions and isolation


@pytest.fixture(scope="module")
def agents_only_client(superadmin_client: ApiClient, anonymous_client: ApiClient, org_id: int):
    """A member who may create agents but not surfaces."""
    yield from role_jwt_client(superadmin_client, anonymous_client, org_id, "E2E Agents Only", AGENT_ONLY_PERMISSIONS)


def agent_names_starting_with(client: ApiClient, prefix: str) -> list[str]:
    listed = page_results(client.get(AGENTS, params={"limit": 1000}).json())
    return sorted(agent["name"] for agent in listed if agent["name"].startswith(prefix))


def test_copying_an_agent_with_owned_surfaces_needs_surfaces_create(
    agents_only_client: ApiClient, source_agent: dict, first_copy: dict
) -> None:
    names_before = agent_names_starting_with(agents_only_client, source_agent["name"])
    response = copy_agent(agents_only_client, source_agent)
    assert_error(response, 403, "agent_with_owned_surfaces_requires_surfaces_create_permission")
    # The refusal comes before anything is written.
    assert agent_names_starting_with(agents_only_client, source_agent["name"]) == names_before


def test_an_agent_without_owned_surfaces_is_copied_with_agents_create_alone(
    tools_client: ApiClient, agents_only_client: ApiClient, shared_surface: dict
) -> None:
    agent = tools_client.post(
        AGENTS,
        json={
            "name": f"e2e-copy-light-{unique_suffix()}",
            "default_surfaces": [{"surface": shared_surface["id"], "place": "all"}],
        },
        expect=201,
    ).json()
    copied = copy_agent(agents_only_client, agent)
    assert copied.status_code == 201, copied.text
    body = copied.json()
    assert body["name"] == f"{agent['name']} #2"
    assert default_surface_entries(body) == {(shared_surface["id"], "all")}


def test_other_organization_cannot_copy_the_agent(
    other_org_superadmin_client: ApiClient, source_agent: dict
) -> None:
    assert_error(copy_agent(other_org_superadmin_client, source_agent), 404, "not_found")
