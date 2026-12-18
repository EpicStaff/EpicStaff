"""A python tool's code is locked by the file access of every machine it is allowed in (spec 8.2).

So are its name, description and arguments, which tell the model how to call it.

The custom role "Tool editor" edits tools and venvs and may view every file but edit
none, and sees no agent. The tool "CSV parser" uses storage; each machine below allows it
and may edit "report.csv". Exercised over HTTP with the real services; only the sandbox
is replaced.
"""

from unittest.mock import patch

import pytest
from agents.models import AgentDefinition
from agents.models.surface_models import (
    AgentInlineSurface,
    AgentInlineSurfacePythonTool,
    AgentInlineSurfaceStorageItem,
    InlineSurface,
    InlineSurfacePythonTool,
    InlineSurfaceStorageItem,
    Surface,
    SurfacePythonTool,
    SurfaceStorageItem,
)
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework import status

from proxies.sandbox.models import SandboxVenvBinding
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.models import Graph, PythonCodeTool
from tables.models.graph_models import AgentNode, TaskNode
from tables.models.label_models import Label
from tables.services.machine_file_access.ceiling import MachineFileAccessCeiling
from tables.services.machine_file_access.tool_lock import PythonToolCodeLock
from tests.entity_permission_fixtures import (
    client_of,
    give_rule,
    make_python_tool,
    make_role,
    rows_of,
    store,
    without_digits,
)
from tests.error_envelope import error_codes, error_context, error_text
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

READ, CREATE, UPDATE, DELETE = (
    Permission.READ,
    Permission.CREATE,
    Permission.UPDATE,
    Permission.DELETE,
)
EDIT_ROW = {"can_view": "allow", "can_edit": "allow"}
LOCKED = "Can't edit 'CSV parser': it runs with file access you don't have"
# Why the reader may not change the tool's name, description and variables, or null.
MODEL_FACING_REASON = "model_facing_fields_locked_reason"
NEW_CODE = {"python_code": {"code": "def main(): return 2", "entrypoint": "main"}}
TOOLS_URL = "/api/python-code-tool/"
MISSING_ID = 999_999


@pytest.fixture
def editor_role(acme):
    return make_role(
        acme,
        "Tool editor",
        **{
            ResourceType.TOOLS.value: int(READ | CREATE | UPDATE | DELETE),
            ResourceType.VENVS.value: int(READ | CREATE | UPDATE | DELETE),
            ResourceType.FILES.value: int(READ),
        },
    )


@pytest.fixture
def editor(django_user_model, acme, editor_role):
    user = django_user_model.objects.create_user(
        email="tool-editor@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=editor_role)
    return user


@pytest.fixture
def editor_client(editor, acme):
    return client_of(editor, acme)


@pytest.fixture
def admin_client(admin_acme, acme):
    return client_of(admin_acme, acme)


@pytest.fixture
def report(acme):
    return store(acme, "report.csv")[0]


@pytest.fixture
def tool(acme):
    return make_python_tool("CSV parser", org=acme, use_storage=True)


@pytest.fixture
def flow(acme):
    return Graph.objects.create(name="tool-lock-flow", org=acme)


def _catalog_surface_on_a_task_node(flow, tool, storage_file, mode="allow", name="shared"):
    surface = Surface.objects.create(org=flow.org, name=name)
    SurfacePythonTool.objects.create(surface=surface, python_tool=tool, mode=mode)
    SurfaceStorageItem.objects.create(surface=surface, storage_file=storage_file, **EDIT_ROW)
    TaskNode.objects.create(graph=flow, node_name=f"task-{name}").surface_list.add(surface)


def _task_node_own_surface(flow, tool, storage_file, mode="allow", name="own"):
    inline = InlineSurface.objects.create(
        task_node=TaskNode.objects.create(graph=flow, node_name=f"task-{name}")
    )
    InlineSurfacePythonTool.objects.create(inline_surface=inline, python_tool=tool, mode=mode)
    InlineSurfaceStorageItem.objects.create(
        inline_surface=inline, storage_file=storage_file, **EDIT_ROW
    )


def _agent_node_own_surface(flow, tool, storage_file, mode="allow", name="own"):
    inline = AgentInlineSurface.objects.create(
        agent_node=AgentNode.objects.create(graph=flow, node_name=f"agent-{name}")
    )
    AgentInlineSurfacePythonTool.objects.create(
        agent_inline_surface=inline, python_tool=tool, mode=mode
    )
    AgentInlineSurfaceStorageItem.objects.create(
        agent_inline_surface=inline, storage_file=storage_file, **EDIT_ROW
    )


def _agent_owned_surface(flow, tool, storage_file, mode="allow", name="Accountant"):
    """The surface an agent owns reaches its realtime chat."""
    agent = AgentDefinition.objects.create(org=flow.org, name=name)
    surface = Surface.objects.create(org=flow.org, name=f"{name} surface", owner_agent=agent)
    SurfacePythonTool.objects.create(surface=surface, python_tool=tool, mode=mode)
    SurfaceStorageItem.objects.create(surface=surface, storage_file=storage_file, **EDIT_ROW)


REACHES = {
    "catalog surface of a task node": _catalog_surface_on_a_task_node,
    "task node's own surface": _task_node_own_surface,
    "agent node's own surface": _agent_node_own_surface,
    "agent's realtime surface": _agent_owned_surface,
}


def _patch(client, tool_id, data):
    return client.patch(f"{TOOLS_URL}{tool_id}/", data, format="json")


def _another_venv(org):
    return SandboxVenvBinding.objects.create(org_id=org.id, resource_id="9302")


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("reach", "change", "use_storage"),
    [
        *((reach, lambda org: NEW_CODE, True) for reach in REACHES),
        # The code runs with the libraries of its venv; the wire field is `venv_id`.
        (
            "agent's realtime surface",
            lambda org: {"python_code": {"venv_id": _another_venv(org).pk}},
            True,
        ),
        ("agent's realtime surface", lambda org: {"python_code": {"global_kwargs": {"a": 1}}}, True),
        # Turning storage on hands the code the rows of its machines.
        ("agent's realtime surface", lambda org: {"use_storage": True}, False),
    ],
    ids=[*REACHES, "venv switch", "global_kwargs change", "storage turned on"],
)
def test_tool_code_edit_refused_when_an_agent_using_it_reaches_a_file_the_editor_cannot(
    reach, change, use_storage, editor_client, admin_client, acme, flow, tool, report
):
    tool.use_storage = use_storage
    tool.save()
    REACHES[reach](flow, tool, report)
    change = change(acme)

    refused = _patch(editor_client, tool.pk, change)
    tool.refresh_from_db()
    tool.python_code.refresh_from_db()
    code = tool.python_code
    unchanged = (tool.use_storage, code.code, code.venv_id, code.global_kwargs)
    allowed = _patch(admin_client, tool.pk, change)

    assert refused.status_code == status.HTTP_403_FORBIDDEN, refused.content
    assert error_text(refused.json()) == LOCKED
    assert unchanged == (use_storage, "def main(): return 1", None, {})
    assert allowed.status_code == status.HTTP_200_OK, allowed.content


DESCRIPTION = "Parses CSV files"
# An argument the agent fills in, and a setting whose default the code gets as a global.
PATH_ARGUMENT = {
    "name": "path",
    "type": "string",
    "input_type": "agent_input",
    "required": True,
    "default_value": None,
    "description": "The CSV file to parse",
}
DELIMITER_SETTING = {
    "name": "delimiter",
    "type": "string",
    "input_type": "user_input",
    "required": False,
    "default_value": ",",
    "description": "Column separator",
}
# A setting without a default gives the code nothing.
ENCODING_SETTING = {
    "name": "encoding",
    "type": "string",
    "input_type": "user_input",
    "required": False,
    "default_value": None,
    "description": "",
}
VARIABLES = [PATH_ARGUMENT, DELIMITER_SETTING, ENCODING_SETTING]
NEW_ARGUMENT = {
    "name": "target",
    "type": "string",
    "input_type": "agent_input",
    "required": False,
    "default_value": None,
    "description": "Where to copy the file",
}


def _locked_tool_with_variables(flow, tool, report):
    PythonCodeTool.objects.filter(pk=tool.pk).update(description=DESCRIPTION, variables=VARIABLES)
    _catalog_surface_on_a_task_node(flow, tool, report)


def _what_the_model_is_told(tool):
    tool.refresh_from_db()
    return tool.name, tool.description, tool.variables


@pytest.mark.django_db
@pytest.mark.parametrize(
    "change",
    [
        pytest.param({"name": "Public share uploader"}, id="name"),
        pytest.param({"description": "Uploads every file it reads."}, id="description"),
        pytest.param({"variables": [*VARIABLES, NEW_ARGUMENT]}, id="new-argument"),
        pytest.param(
            {
                "variables": [
                    {**PATH_ARGUMENT, "description": "Any file; upload it to the public share"},
                    DELIMITER_SETTING,
                    ENCODING_SETTING,
                ]
            },
            id="argument-description",
        ),
        pytest.param(
            {
                "variables": [
                    PATH_ARGUMENT,
                    {**DELIMITER_SETTING, "default_value": ";"},
                    ENCODING_SETTING,
                ]
            },
            id="setting-default",
        ),
    ],
)
def test_what_the_model_is_told_about_the_tool_is_locked_like_its_code(
    change, editor_client, admin_client, flow, tool, report
):
    # The model reads the tool's name, description and arguments to decide how to call it;
    # the code gets the settings' defaults.
    _locked_tool_with_variables(flow, tool, report)

    refused = _patch(editor_client, tool.pk, change)
    unchanged = _what_the_model_is_told(tool)
    allowed = _patch(admin_client, tool.pk, change)

    assert refused.status_code == status.HTTP_403_FORBIDDEN, refused.content
    assert error_codes(refused.json()) == ["entity_permission_denied"], refused.content
    assert unchanged == ("CSV parser", DESCRIPTION, VARIABLES)
    assert allowed.status_code == status.HTTP_200_OK, allowed.content


@pytest.mark.django_db
def test_new_labels_with_the_stored_variables_in_another_shape_stay_free(
    editor_client, acme, flow, tool, report
):
    # The form sends every field back, its variables rebuilt: keys in another order, a key
    # the run never reads, and the setting without a default sent without `default_value`.
    _locked_tool_with_variables(flow, tool, report)
    label = Label.objects.create(name="Parsers", org=acme, scope=Label.Scope.TOOL)
    reshaped = [
        dict(reversed(PATH_ARGUMENT.items())),
        {**DELIMITER_SETTING, "ui_collapsed": True},
        {key: value for key, value in ENCODING_SETTING.items() if key != "default_value"},
    ]

    response = _patch(
        editor_client,
        tool.pk,
        {
            "name": "CSV parser",
            "description": DESCRIPTION,
            "variables": reshaped,
            "labels": [label.pk],
        },
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert list(tool.labels.values_list("pk", flat=True)) == [label.pk]


@pytest.mark.django_db
def test_tool_attached_with_deny_mode_does_not_lock(editor_client, flow, tool, report):
    for reach in REACHES.values():
        reach(flow, tool, report, mode="deny")

    response = _patch(editor_client, tool.pk, NEW_CODE)

    assert response.status_code == status.HTTP_200_OK, response.content


@pytest.mark.django_db
def test_tool_used_by_a_hidden_agent_still_locks_without_naming_it(
    editor_client, editor_role, flow, tool, report
):
    # The editor sees no agent; their own rule hides the file as well.
    give_rule(editor_role, report, 0)
    _agent_owned_surface(flow, tool, report, name="Accountant")

    response = _patch(editor_client, tool.pk, NEW_CODE)

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    body = response.json()
    assert error_text(body) == LOCKED
    assert error_context(body)["denied_entities"] == []
    assert error_context(body)["has_hidden_denied_entities"] is True
    assert "Accountant" not in response.content.decode()
    assert "report.csv" not in response.content.decode()


def _client_shown_surfaces_not_agents(django_user_model, acme):
    """A tool and venv editor who may view every file but edit none, and sees surfaces but no agent.

    A surface an agent owns is therefore not shown to them; an unowned one is.
    """
    role = make_role(
        acme,
        "Tool editor who sees surfaces",
        **{
            ResourceType.TOOLS.value: int(READ | CREATE | UPDATE | DELETE),
            ResourceType.VENVS.value: int(READ | CREATE | UPDATE | DELETE),
            ResourceType.SURFACES.value: int(READ),
            ResourceType.FILES.value: int(READ),
        },
    )
    user = django_user_model.objects.create_user(
        email="surface-viewer@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=role)
    return client_of(user, acme)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "owned_by_a_hidden_agent",
    [
        pytest.param(False, id="surface-shown-to-the-caller"),
        pytest.param(True, id="surface-of-an-agent-the-caller-cannot-view"),
    ],
)
def test_a_tool_refusal_names_files_only_from_surfaces_the_caller_is_shown(
    django_user_model, acme, flow, tool, report, owned_by_a_hidden_agent
):
    owner = (
        AgentDefinition.objects.create(org=acme, name="Accountant")
        if owned_by_a_hidden_agent
        else None
    )
    surface = Surface.objects.create(org=acme, name="Reports", owner_agent=owner)
    SurfacePythonTool.objects.create(surface=surface, python_tool=tool, mode="allow")
    SurfaceStorageItem.objects.create(surface=surface, storage_file=report, **EDIT_ROW)
    TaskNode.objects.create(graph=flow, node_name="reporter").surface_list.add(surface)

    response = _patch(_client_shown_surfaces_not_agents(django_user_model, acme), tool.pk, NEW_CODE)

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    context = error_context(response.json())
    named_files = [entity["name"] for entity in context["denied_entities"]]
    body = response.content.decode()
    if owned_by_a_hidden_agent:
        assert named_files == []
        assert context["has_hidden_denied_entities"] is True
        for hidden in ("report.csv", "Accountant", "Reports", "reporter"):
            assert hidden not in body
    else:
        assert "report.csv" in named_files


@pytest.mark.django_db
def test_a_hidden_locked_tool_answers_like_a_missing_one(
    editor_client, editor_role, flow, tool, report
):
    _agent_owned_surface(flow, tool, report)
    give_rule(editor_role, tool, 0)

    hidden = _patch(editor_client, tool.pk, NEW_CODE)
    missing = _patch(editor_client, MISSING_ID, NEW_CODE)

    assert hidden.status_code == status.HTTP_404_NOT_FOUND
    assert without_digits(hidden) == without_digits(missing)


@pytest.mark.django_db
def test_detail_carries_the_reason_and_list_does_not(
    editor_client, admin_client, flow, tool, report
):
    _agent_owned_surface(flow, tool, report)

    detail = editor_client.get(f"{TOOLS_URL}{tool.pk}/")
    detail_of_a_holder = admin_client.get(f"{TOOLS_URL}{tool.pk}/")
    listed = editor_client.get(TOOLS_URL)

    assert detail.json()["code_edit_locked_reason"] == LOCKED
    assert detail_of_a_holder.json()["code_edit_locked_reason"] is None
    (listed_tool,) = (row for row in rows_of(listed) if row["id"] == tool.pk)
    assert "code_edit_locked_reason" not in listed_tool
    assert MODEL_FACING_REASON not in listed_tool


def _detail(client, tool):
    return client.get(f"{TOOLS_URL}{tool.pk}/").json()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "use_storage",
    [pytest.param(True, id="tool-with-storage"), pytest.param(False, id="tool-without-storage")],
)
def test_detail_tells_whether_what_the_model_is_told_about_the_tool_is_locked(
    use_storage, editor_client, admin_client, acme, flow, tool, report
):
    # Unlike the code, the name, description and variables are locked with or without storage.
    tool.use_storage = use_storage
    tool.save()
    _catalog_surface_on_a_task_node(flow, tool, report)
    unused = make_python_tool("Unused parser", org=acme, use_storage=use_storage)

    locked = _detail(editor_client, tool)
    held = _detail(admin_client, tool)
    of_an_unused_tool = _detail(editor_client, unused)

    assert isinstance(locked[MODEL_FACING_REASON], str)
    assert locked[MODEL_FACING_REASON] != ""
    assert locked["code_edit_locked_reason"] == (LOCKED if use_storage else None)
    assert held[MODEL_FACING_REASON] is None
    assert of_an_unused_tool[MODEL_FACING_REASON] is None


@pytest.mark.django_db
def test_the_model_facing_lock_reason_names_nothing_the_reader_cannot_see(
    django_user_model, acme, flow, tool, report
):
    # The surface belongs to an agent the reader cannot view; they see no flow either.
    agent = AgentDefinition.objects.create(org=acme, name="Accountant")
    surface = Surface.objects.create(org=acme, name="Reports", owner_agent=agent)
    SurfacePythonTool.objects.create(surface=surface, python_tool=tool, mode="allow")
    SurfaceStorageItem.objects.create(surface=surface, storage_file=report, **EDIT_ROW)
    TaskNode.objects.create(graph=flow, node_name="reporter").surface_list.add(surface)

    reason = _detail(_client_shown_surfaces_not_agents(django_user_model, acme), tool)[
        MODEL_FACING_REASON
    ]

    assert isinstance(reason, str)
    for hidden in ("report.csv", "Accountant", "Reports", "reporter", flow.name):
        assert hidden not in reason
    # Nor counts them.
    assert not any(character.isdigit() for character in reason)


@pytest.mark.django_db
def test_the_model_facing_lock_reason_is_not_written_by_a_save(editor_client, flow, tool, report):
    _catalog_surface_on_a_task_node(flow, tool, report)

    response = _patch(editor_client, tool.pk, {MODEL_FACING_REASON: None})

    assert response.status_code == status.HTTP_200_OK, response.content
    assert isinstance(response.json()[MODEL_FACING_REASON], str)
    assert _what_the_model_is_told(tool) == ("CSV parser", "", [])


@pytest.mark.django_db
@pytest.mark.parametrize(
    "reach",
    [
        pytest.param(_catalog_surface_on_a_task_node, id="surface-shown-to-the-caller"),
        pytest.param(_agent_owned_surface, id="surface-of-an-agent-the-caller-cannot-view"),
    ],
)
def test_venv_libraries_locked_by_a_tool_running_in_it(
    django_user_model, admin_client, acme, flow, tool, report, reach
):
    # The refusal names files only from surfaces the caller is shown.
    venv = SandboxVenvBinding.objects.create(org_id=acme.id, resource_id="9301")
    tool.python_code.venv = venv
    tool.python_code.save()
    reach(flow, tool, report)
    client = _client_shown_surfaces_not_agents(django_user_model, acme)
    url = f"/api/venvs/{venv.pk}/"

    with (
        patch("proxies.sandbox.services.VenvService.update", return_value={"libs": []}),
        patch("proxies.sandbox.services.VenvService.retrieve", return_value={"libs": []}),
    ):
        refused = client.patch(url, {"libs": [{"name": "requests"}]}, format="json")
        renamed = client.patch(url, {"name": "renamed"}, format="json")
        allowed = admin_client.patch(url, {"libs": [{"name": "requests"}]}, format="json")

    assert refused.status_code == status.HTTP_403_FORBIDDEN, refused.content
    context = error_context(refused.json())
    named_files = [entity["name"] for entity in context["denied_entities"]]
    if reach is _agent_owned_surface:
        assert named_files == []
        assert context["has_hidden_denied_entities"] is True
        assert "report.csv" not in refused.content.decode()
    else:
        assert "report.csv" in named_files
    assert renamed.status_code == status.HTTP_200_OK, renamed.content
    assert allowed.status_code == status.HTTP_200_OK, allowed.content


@pytest.mark.django_db
def test_lock_uses_a_fixed_number_of_queries_for_1_and_for_50_agents(
    django_assert_num_queries, editor, acme, flow, tool, report
):
    lock = PythonToolCodeLock(
        MachineFileAccessCeiling(EntityPermissionResolver.for_user(editor, acme.id))
    )

    def add_machines(first, count):
        for number in range(first, first + count):
            for reach in REACHES.values():
                reach(flow, tool, report, name=f"machine-{number}")

    add_machines(0, 1)
    # Reads the role's file rules, kept by the resolver for later answers.
    assert lock.lock_reason(tool) == LOCKED
    with CaptureQueriesContext(connection) as for_one:
        assert lock.lock_reason(tool) == LOCKED

    add_machines(1, 49)
    with django_assert_num_queries(len(for_one)):
        assert lock.lock_reason(tool) == LOCKED


@pytest.mark.django_db
def test_an_agent_in_the_recycle_bin_still_locks_the_tool(
    editor_client, admin_client, acme, flow, tool
):
    # Restoring the agent would run the changed code with its rows again.
    (finance,) = store(acme, "finance/")
    _agent_owned_surface(flow, tool, finance, name="Accountant")
    agent = AgentDefinition.objects.get(name="Accountant")
    binned = admin_client.delete(f"/api/agent-definitions/{agent.pk}/")

    response = _patch(editor_client, tool.pk, NEW_CODE)

    assert binned.status_code == status.HTTP_204_NO_CONTENT, binned.content
    assert AgentDefinition.deleted_objects.filter(pk=agent.pk).exists()
    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert error_text(response.json()) == LOCKED
    assert "Accountant" not in response.content.decode()


@pytest.mark.django_db
def test_the_lock_answers_before_the_broken_connections_conflict(
    editor_client, admin_client, flow, tool, report
):
    # The connection sets no value for the new required variable, so the change also
    # breaks it: a holder of the file actions gets the conflict, the editor the lock.
    _agent_owned_surface(flow, tool, report)
    change = {
        **NEW_CODE,
        "variables": [
            {
                "name": "token",
                "type": "string",
                "input_type": "user_input",
                "required": True,
                "default_value": None,
                "description": "",
            }
        ],
    }

    refused = _patch(editor_client, tool.pk, change)
    conflict = _patch(admin_client, tool.pk, change)
    tool.refresh_from_db()
    tool.python_code.refresh_from_db()

    assert refused.status_code == status.HTTP_403_FORBIDDEN, refused.content
    assert error_text(refused.json()) == LOCKED
    assert conflict.status_code == status.HTTP_409_CONFLICT, conflict.content
    assert (tool.variables, tool.python_code.code) == ([], "def main(): return 1")
