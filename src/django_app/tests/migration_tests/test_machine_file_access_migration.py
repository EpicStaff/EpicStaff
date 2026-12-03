"""tables 0310 gives every machine the file access it had through flow attachments and node flags.

Invariants: no machine loses a (path, action) it reached before the upgrade, except the
owner's documented exceptions (an explicit deny in a storage tool's combination now applies
to the tool, logged; the run-wide storage account handed to every python tool of a run is
closed, logged per organization; an attachment to a binned file gives nothing); a code node
slot gets one row per file its flow attached, with the actions its flags gave; File
Extractor and Audio nodes view every attachment; a task or agent node's surface rows that
the flow capped become deny rows in its own surface, except a folder broader than an
attachment (logged over-grant); what a python tool with storage reached goes into the
node's own surface, or for a realtime chat into a new surface the agent owns, never a shared one;
stored versions get the same; binned flows and nodes are converted like live ones; a
binned file gets no row; a second run changes nothing; a broken snapshot is left alone.

The next migration drops the flags and the attachments 0310 reads, so the module moves
the tables back to 0310 once (and forward to the latest state when it is done); each test
calls the migration's function with the app registry as of 0310. Every model is reached
through that registry, never at the latest state. One test goes through `migrate` from
0309 instead, to pin that the migration runs that function.
"""

import uuid
from importlib import import_module

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader
from django.utils import timezone
from loguru import logger

BEFORE = ("tables", "0309_node_storage_access_lists")
MIGRATION = ("tables", "0310_machine_file_access_from_attachments")
migration = import_module(f"tables.migrations.{MIGRATION[1]}")

FLAGS = ("can_list", "can_view", "can_edit", "can_delete")
ACTION_OF_GRANT = {
    "read": ("can_list", "can_view"),
    "write": ("can_edit",),
    "delete": ("can_delete",),
}

pytestmark = pytest.mark.django_db


def allow(*flags, deny=()):
    """Row flags: the named ones allowed, `deny` denied, the rest unset."""
    return {
        flag: "allow" if flag in flags else "deny" if flag in deny else "unset" for flag in FLAGS
    }


DENY_ALL = allow(deny=FLAGS)
EVERY_ACTION = allow(*FLAGS)


class World:
    """One organization's files, flows, nodes and surfaces, stored as they are after 0309."""

    def __init__(self, apps):
        self.apps = apps
        self.org = self.model("rbac", "Organization").objects.create(name="File access org")
        self.files = {}

    def model(self, app_label, name):
        return self.apps.get_model(app_label, name)

    def migrate(self):
        migration.give_machines_the_file_access_they_had(self.apps, None)

    def file(self, path, *, binned=False):
        if path not in self.files:
            name = path.rstrip("/").rsplit("/", 1)[-1]
            self.files[path] = self.model("tables", "StorageFile").objects.create(
                org=self.org,
                path=path,
                name=name,
                item_type="folder" if path.endswith("/") else "file",
                parent_path=path.rstrip("/")[: -len(name)],
                **_binned_fields(uuid.uuid4() if binned else None),
            )
        return self.files[path]

    def flow(self, *attached, batch=None):
        graph = self.model("tables", "Graph").objects.create(
            name=f"Flow {uuid.uuid4().hex[:6]}", org=self.org, **_binned_fields(batch)
        )
        for path in attached:
            self.model("tables", "GraphStorageFile").objects.create(
                graph=graph, storage_file=self.file(path), **_binned_fields(batch)
            )
        return graph

    def node(self, model_name, graph, batch=None, **fields):
        if model_name in ("PythonNode", "WebhookTriggerNode"):
            fields["python_code"] = self.model("tables", "PythonCode").objects.create(code="x")
            fields.setdefault("node_name", f"{model_name} {uuid.uuid4().hex[:6]}")
        return self.model("tables", model_name).objects.create(
            graph=graph, **fields, **_binned_fields(batch)
        )

    def surface(self, name, rows, *, storage_tool=None, tools=(), owner_agent=None):
        """A catalog surface with `{path: flags}` rows and python tool connections.

        `storage_tool` True / False connects a new tool with / without storage, allowed;
        `tools` are (tool, mode) connections.
        """
        surface = self.model("agents", "Surface").objects.create(
            org=self.org, name=name, owner_agent=owner_agent
        )
        for path, flags in rows.items():
            self.model("agents", "SurfaceStorageItem").objects.create(
                surface=surface, storage_file=self.file(path), **flags
            )
        if storage_tool is not None:
            tools = [*tools, (self.tool(use_storage=storage_tool), "allow")]
        for tool, mode in tools:
            self.model("agents", "SurfacePythonTool").objects.create(
                surface=surface, python_tool=tool, mode=mode
            )
        return surface

    def tool(self, *, use_storage=True):
        return self.model("tables", "PythonCodeTool").objects.create(
            org=self.org,
            name=f"Tool {uuid.uuid4().hex[:6]}",
            description="",
            python_code=self.model("tables", "PythonCode").objects.create(code="x"),
            use_storage=use_storage,
        )

    def agent(self, name, *, default_surfaces=()):
        """An agent with `(surface, place)` default surfaces."""
        agent = self.model("agents", "AgentDefinition").objects.create(org=self.org, name=name)
        for surface, place in default_surfaces:
            self.model("agents", "AgentDefaultSurface").objects.create(
                agent_definition=agent, surface=surface, place=place
            )
        return agent

    def agent_node(self, model_name, graph, surfaces=(), own_rows=None, batch=None):
        node = self.node(model_name, graph, batch)
        node.surface_list.set(surfaces)
        if own_rows is not None:
            own_surface = self._own_surface_model(model_name).objects.create(
                **{_NODE_FIELD[model_name]: node}, **_binned_fields(batch)
            )
            for path, flags in own_rows.items():
                self._own_row_model(model_name).objects.create(
                    **{_OWN_SURFACE_FIELD[model_name]: own_surface},
                    storage_file=self.file(path),
                    **flags,
                    **_binned_fields(batch),
                )
        return node

    # ---- reading what the migration left ----

    def surfaces_owned_by(self, agent):
        return list(self.model("agents", "Surface").objects.filter(owner_agent=agent))

    def dedicated_surface(self, agent):
        """The one surface the migration made for the agent's chat (a second run made no other)."""
        (surface,) = [
            surface
            for surface in self.surfaces_owned_by(agent)
            if surface.name == f"Migrated file access (agent {agent.pk})"
        ]
        return surface

    def realtime_defaults(self, surface):
        """The agents that have `surface` as a default surface, with its places, realtime only."""
        rows = self.model("agents", "AgentDefaultSurface").objects.filter(surface=surface)
        assert {row.place for row in rows} == {"realtime"}
        return [row.agent_definition_id for row in rows]

    def list_rows(self, node, list_field="storage_access_list"):
        node = type(node).objects.get(pk=node.pk)
        list_id = getattr(node, f"{list_field}_id")
        if list_id is None:
            return None
        return _rows(
            self.model("tables", "NodeStorageAccessItem").objects.filter(access_list_id=list_id)
        )

    def surface_rows(self, surface):
        return _rows(self.model("agents", "SurfaceStorageItem").objects.filter(surface=surface))

    def own_surface(self, node):
        model_name = type(node).__name__
        return (
            self._own_surface_model(model_name)
            .objects.filter(**{_NODE_FIELD[model_name]: node})
            .first()
        )

    def own_rows(self, node):
        own_surface = self.own_surface(node)
        if own_surface is None:
            return None
        model_name = type(node).__name__
        return _rows(
            self._own_row_model(model_name).objects.filter(
                **{_OWN_SURFACE_FIELD[model_name]: own_surface}
            )
        )

    def _own_surface_model(self, model_name):
        return self.model(
            "agents", "InlineSurface" if model_name == "TaskNode" else "AgentInlineSurface"
        )

    def _own_row_model(self, model_name):
        return self.model(
            "agents",
            "InlineSurfaceStorageItem"
            if model_name == "TaskNode"
            else "AgentInlineSurfaceStorageItem",
        )


_NODE_FIELD = {"TaskNode": "task_node", "AgentNode": "agent_node"}
_OWN_SURFACE_FIELD = {"TaskNode": "inline_surface", "AgentNode": "agent_inline_surface"}


def _binned_fields(batch):
    if batch is None:
        return {}
    return {"active": False, "soft_deleted_at": timezone.now(), "soft_delete_batch": batch}


def _rows(items):
    return {
        item.storage_file.path: {flag: getattr(item, flag) for flag in FLAGS}
        for item in items.select_related("storage_file")
    }


@pytest.fixture(scope="module")
def migration_apps():
    return MigrationLoader(None, ignore_no_migrations=True).project_state(MIGRATION).apps


@pytest.fixture(scope="module", autouse=True)
def tables_at_0310(django_db_setup, django_db_blocker):
    # Once per module: moving the schema costs tens of seconds.
    with django_db_blocker.unblock():
        MigrationExecutor(connection).migrate([MIGRATION])
    yield
    with django_db_blocker.unblock():
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())


@pytest.fixture
def world(migration_apps):
    return World(migration_apps)


@pytest.fixture
def warnings():
    messages = []
    sink_id = logger.add(lambda message: messages.append(str(message)), level="WARNING")
    yield messages
    logger.remove(sink_id)


@pytest.fixture
def restore_latest_schema():
    # The flush after a transactional test needs the latest tables. Leaves the module at
    # the latest state, so the test using it is the module's last one.
    yield
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


@pytest.mark.parametrize(
    "model_name, list_field, flags, expected",
    [
        (
            "PythonNode",
            "storage_access_list",
            {"storage_grant_read": True, "storage_grant_write": True},
            allow("can_list", "can_view", "can_edit"),
        ),
        (
            "WebhookTriggerNode",
            "storage_access_list",
            {"storage_grant_delete": True},
            allow("can_delete"),
        ),
        (
            "ClassificationDecisionTableNode",
            "pre_storage_access_list",
            {"pre_storage_grant_read": True, "post_storage_grant_delete": True},
            allow("can_list", "can_view"),
        ),
        (
            "ClassificationDecisionTableNode",
            "post_storage_access_list",
            {"pre_storage_grant_read": True, "post_storage_grant_delete": True},
            allow("can_delete"),
        ),
    ],
)
def test_python_node_with_read_and_write_gets_rows_for_every_attachment(
    world, model_name, list_field, flags, expected
):
    flow = world.flow("reports/", "notes.txt")
    world.file("elsewhere.txt")
    node = world.node(model_name, flow, **flags)

    world.migrate()

    assert world.list_rows(node, list_field) == {"reports/": expected, "notes.txt": expected}


def test_node_without_flags_gets_no_rows(world):
    without_flags = world.node("PythonNode", world.flow("reports/"))
    flow_without_attachments = world.node(
        "PythonNode", world.flow(), storage_grant_read=True, storage_grant_write=True
    )
    cdt_post_only = world.node(
        "ClassificationDecisionTableNode", world.flow("reports/"), post_storage_grant_read=True
    )

    world.migrate()

    assert world.list_rows(without_flags) is None
    assert world.list_rows(flow_without_attachments) is None
    assert world.list_rows(cdt_post_only, "pre_storage_access_list") is None


@pytest.mark.parametrize("model_name", ["FileExtractorNode", "AudioTranscriptionNode"])
def test_file_extractor_gets_view_rows(world, model_name):
    node = world.node(model_name, world.flow("reports/", "notes.txt"))
    without_attachments = world.node(model_name, world.flow())

    world.migrate()

    view = allow("can_list", "can_view")
    assert world.list_rows(node) == {"reports/": view, "notes.txt": view}
    assert world.list_rows(without_attachments) is None


@pytest.mark.parametrize("model_name", ["TaskNode", "AgentNode"])
@pytest.mark.parametrize(
    "own_rows",
    [None, {"notes.txt": allow("can_edit"), "drafts/x.txt": allow("can_view")}],
    ids=["no-own-surface", "own-surface"],
)
def test_agent_surface_row_outside_the_attachments_gets_a_deny_row(world, model_name, own_rows):
    flow = world.flow("reports/", "notes.txt")
    shared = world.surface(
        "Shared",
        {
            "reports/q1.csv": allow("can_view"),
            "secret.txt": allow("can_view", "can_edit"),
            "never-allowed.txt": allow(deny=("can_view",)),
        },
    )
    node = world.agent_node(model_name, flow, [shared], own_rows)

    world.migrate()

    expected = {"secret.txt": DENY_ALL}
    if own_rows is not None:
        expected |= {"notes.txt": allow("can_edit"), "drafts/x.txt": DENY_ALL}
    assert world.own_rows(node) == expected
    # The shared surface keeps its rows: other places use it without this flow's cap.
    assert world.surface_rows(shared)["secret.txt"] == allow("can_view", "can_edit")


def test_surface_folder_broader_than_an_attachment_gets_no_deny_row(world, warnings):
    flow = world.flow("data/a.csv")
    shared = world.surface("Shared", {"data/": allow("can_view")})
    node = world.agent_node("TaskNode", flow, [shared])

    world.migrate()

    assert world.own_rows(node) is None
    over_grants = [
        message for message in warnings if "over-grant" in message and "data/" in message
    ]
    assert len(over_grants) == 1
    assert f"org={world.org.pk} flow={flow.pk}" in over_grants[0]


@pytest.mark.parametrize("model_name", ["TaskNode", "AgentNode"])
def test_surface_with_a_storage_tool_keeps_write_and_delete(world, model_name):
    flow = world.flow("reports/", "notes.txt", "unused.txt")
    rows = {
        "reports/": allow("can_view"),
        "notes.txt": allow("can_view", deny=("can_delete",)),
        "unused.txt": allow(),
        "outside.txt": allow("can_view"),
    }
    with_tool = world.surface("With storage tool", rows, storage_tool=True)
    node = world.agent_node(model_name, flow, [with_tool])
    without_storage = world.agent_node(
        model_name,
        flow,
        [
            world.surface(
                "Tool without storage", {"reports/": allow("can_view")}, storage_tool=False
            )
        ],
    )

    world.migrate()

    assert world.own_rows(node) == {
        "reports/": EVERY_ACTION,
        "notes.txt": EVERY_ACTION,
        "outside.txt": DENY_ALL,
    }
    # The surface's deny still wins in the node's credential, as decided (D1).
    assert ("notes.txt", "can_delete") not in _reach(_machine_rows(world, node))
    # Shared surfaces are never widened: other nodes and chats using them get nothing more.
    assert world.surface_rows(with_tool) == rows
    assert world.own_rows(without_storage) is None


def test_rows_a_storage_tool_reached_on_another_surface_go_to_the_node_own_surface(world):
    flow = world.flow("reports/")
    tool = world.tool()
    tool_surface = world.surface("Tools", {}, tools=[(tool, "allow")])
    files_surface = world.surface("Reports", {"reports/": allow("can_view")})
    denying_surface = world.surface("No tool", {}, tools=[(tool, "deny")])
    node = world.agent_node("AgentNode", flow, [tool_surface, files_surface])
    tool_denied = world.agent_node(
        "AgentNode", flow, [tool_surface, files_surface, denying_surface]
    )
    without_tool = world.agent_node("AgentNode", flow, [files_surface])

    world.migrate()

    assert world.own_rows(node) == {"reports/": EVERY_ACTION}
    # A tool denied by any surface of the node never ran there.
    assert world.own_rows(tool_denied) is None
    assert world.own_rows(without_tool) is None
    assert world.surface_rows(files_surface) == {"reports/": allow("can_view")}


def test_a_storage_tool_in_a_chat_keeps_its_actions_in_a_dedicated_owned_surface(world):
    tool_surface = world.surface("Chat tools", {"reports/": allow("can_view")}, storage_tool=True)
    owner = world.agent("Owner", default_surfaces=[(tool_surface, "realtime")])
    owned = world.surface("Owned by owner", {"notes.txt": allow("can_list")}, owner_agent=owner)
    # A flow node listing the agent's existing owned surface must gain nothing.
    node = world.agent_node("AgentNode", world.flow("reports/", "notes.txt"), [owned])
    no_owned = world.agent("No owned surface", default_surfaces=[(tool_surface, "all")])
    flow_only = world.agent("Flow only", default_surfaces=[(tool_surface, "flow")])

    world.migrate()
    world.migrate()

    owner_dedicated = world.dedicated_surface(owner)
    assert world.surface_rows(owner_dedicated) == {
        "reports/": EVERY_ACTION,
        "notes.txt": EVERY_ACTION,
    }
    assert world.realtime_defaults(owner_dedicated) == [owner.pk]
    assert world.surface_rows(owned) == {"notes.txt": allow("can_list")}
    assert world.own_rows(node) is None
    no_owned_dedicated = world.dedicated_surface(no_owned)
    assert world.surface_rows(no_owned_dedicated) == {"reports/": EVERY_ACTION}
    assert world.realtime_defaults(no_owned_dedicated) == [no_owned.pk]
    assert world.surfaces_owned_by(flow_only) == []
    assert world.surface_rows(tool_surface) == {"reports/": allow("can_view")}


def test_a_taken_name_gives_the_dedicated_surface_the_first_free_number(world):
    tool_surface = world.surface("Chat tools", {"reports/": allow("can_view")}, storage_tool=True)
    agent = world.agent("Agent", default_surfaces=[(tool_surface, "realtime")])
    other = world.agent("Other")
    world.surface(f"Migrated file access (agent {agent.pk})", {}, owner_agent=other)

    world.migrate()
    world.migrate()

    (dedicated,) = world.surfaces_owned_by(agent)
    assert dedicated.name == f"Migrated file access (agent {agent.pk}, 2)"
    assert world.surface_rows(dedicated) == {"reports/": EVERY_ACTION}
    assert world.realtime_defaults(dedicated) == [agent.pk]


def test_an_explicit_deny_in_a_storage_tool_combination_now_applies(world, warnings):
    flow = world.flow("notes.txt", "reports/")
    surface = world.surface(
        "Tool and files",
        {
            "notes.txt": allow("can_view", deny=("can_edit",)),
            "reports/": allow("can_view"),
            "reports/final.csv": allow(deny=("can_delete",)),
        },
        storage_tool=True,
    )
    node = world.agent_node("TaskNode", flow, [surface])

    world.migrate()

    # The tool had every action on these paths; the denies now take edit and delete.
    reached = _reach(_machine_rows(world, node))
    assert ("notes.txt", "can_delete") in reached
    assert ("notes.txt", "can_edit") not in reached
    assert ("reports/final.csv", "can_delete") not in reached
    denies = sorted(
        message.split("machine=")[1].split(" path=")[1].strip()
        for message in warnings
        if "storage tool: explicit deny now applies" in message
    )
    assert denies == ["notes.txt flag=can_edit", "reports/final.csv flag=can_delete"]
    over_granted = [message for message in warnings if "(storage tool: every action)" in message]
    assert sorted(message.split(" path=")[1].split(" (")[0] for message in over_granted) == [
        "notes.txt",
        "reports/",
    ]


def test_attachment_to_a_binned_file_does_not_fail(world):
    world.file("old.txt", binned=True)
    world.file("gone.txt", binned=True)
    flow = world.flow("old.txt", "notes.txt")
    node = world.node("PythonNode", flow, storage_grant_read=True)
    # A surface row of a binned file reached nothing, so it needs no deny row.
    shared = world.surface(
        "Shared", {"notes.txt": allow("can_view"), "gone.txt": allow("can_view")}
    )
    agent = world.agent_node("TaskNode", flow, [shared])

    world.migrate()

    assert world.list_rows(node) == {"notes.txt": allow("can_list", "can_view")}
    assert world.own_rows(agent) is None


def test_binned_flow_and_nodes_are_converted_like_live_ones(world):
    batch = uuid.uuid4()
    flow = world.flow("reports/", batch=batch)
    code_node = world.node("PythonNode", flow, batch, storage_grant_read=True)
    shared = world.surface("Shared", {"secret.txt": allow("can_view")})
    agent = world.agent_node("TaskNode", flow, [shared], batch=batch)

    world.migrate()

    assert world.list_rows(code_node) == {"reports/": allow("can_list", "can_view")}
    assert world.own_rows(agent) == {"secret.txt": DENY_ALL}
    # The created own surface and its row come back with the node's restore.
    own_surface = world.own_surface(agent)
    own_row = world.model("agents", "InlineSurfaceStorageItem").objects.get(
        inline_surface=own_surface
    )
    assert (own_surface.active, own_surface.soft_delete_batch) == (False, batch)
    assert (own_row.active, own_row.soft_delete_batch) == (False, batch)


def test_snapshot_nodes_get_lists_and_a_broken_snapshot_is_skipped(world):
    flow = world.flow("reports/", "notes.txt")
    shared = world.surface(
        "Shared", {"secret.txt": allow("can_view"), "reports/a.csv": allow("can_view")}
    )
    reports, notes, secret = (
        world.file(path).pk for path in ("reports/", "notes.txt", "secret.txt")
    )
    tool = world.tool()
    tool_surface = world.surface("Tools", {"notes.txt": allow("can_view")}, tools=[(tool, "allow")])
    snapshot = {
        "nodes": [
            {"id": 1, "node_type": "PythonNode", "node_name": "code", "storage_grant_read": True},
            {
                "id": 2,
                "node_type": "ClassificationDecisionTableNode",
                "node_name": "cdt",
                "post_storage_grant_write": True,
            },
            {"id": 3, "node_type": "FileExtractorNode", "node_name": "extract"},
            {
                "id": 4,
                "node_type": "TaskNode",
                "node_name": "task",
                "surface_list": [shared.pk],
                "inline_surface": None,
            },
            {"id": 5, "node_type": "PythonNode", "node_name": "no flags"},
            {
                "id": 6,
                "node_type": "TaskNode",
                "node_name": "tool",
                "surface_list": [tool_surface.pk],
            },
            {
                "id": 7,
                "node_type": "AgentNode",
                "node_name": "own tool",
                "inline_surface": {
                    "instructions": "Keep",
                    "tools": {"PythonCodeTool": [{"python_tool_id": tool.pk, "mode": "allow"}]},
                    "knowledge": [],
                    "storage_items": [{"storage_file_id": reports, **allow("can_view")}],
                },
            },
        ],
        "edges": [],
    }
    version = world.model("tables", "GraphVersion").objects.create(
        graph=flow, name="v1", snapshot=snapshot
    )
    broken = world.model("tables", "GraphVersion").objects.create(
        graph=flow,
        name="broken",
        snapshot={"nodes": [{"node_type": "TaskNode", "surface_list": "x"}]},
    )

    world.migrate()

    view = {"can_list": "allow", "can_view": "allow", "can_edit": "unset", "can_delete": "unset"}
    edit = {"can_list": "unset", "can_view": "unset", "can_edit": "allow", "can_delete": "unset"}
    nodes = {
        node["id"]: node for node in type(version).objects.get(pk=version.pk).snapshot["nodes"]
    }
    assert nodes[1]["storage_access_list"] == [
        {"storage_file_id": reports, **view},
        {"storage_file_id": notes, **view},
    ]
    assert nodes[2]["post_storage_access_list"] == [
        {"storage_file_id": reports, **edit},
        {"storage_file_id": notes, **edit},
    ]
    assert "pre_storage_access_list" not in nodes[2]
    assert nodes[3]["storage_access_list"] == [
        {"storage_file_id": reports, **view},
        {"storage_file_id": notes, **view},
    ]
    assert nodes[4]["inline_surface"] == {
        "instructions": "",
        "tools": {},
        "knowledge": [],
        "storage_items": [{"storage_file_id": secret, **DENY_ALL}],
    }
    assert "storage_access_list" not in nodes[5]
    assert nodes[6]["inline_surface"]["storage_items"] == [
        {"storage_file_id": notes, **EVERY_ACTION}
    ]
    assert nodes[7]["inline_surface"] == {
        "instructions": "Keep",
        "tools": {"PythonCodeTool": [{"python_tool_id": tool.pk, "mode": "allow"}]},
        "knowledge": [],
        "storage_items": [{"storage_file_id": reports, **EVERY_ACTION}],
    }
    assert type(broken).objects.get(pk=broken.pk).snapshot == broken.snapshot


def test_migration_runs_twice_without_duplicates(world):
    flow = world.flow("reports/", "notes.txt")
    code_node = world.node("PythonNode", flow, storage_grant_read=True, storage_grant_delete=True)
    shared = world.surface(
        "Shared",
        {"secret.txt": allow("can_view"), "notes.txt": allow("can_view")},
        storage_tool=True,
    )
    agent = world.agent_node("AgentNode", flow, [shared])
    version = world.model("tables", "GraphVersion").objects.create(
        graph=flow,
        name="v1",
        snapshot={
            "nodes": [
                {"id": 1, "node_type": "PythonNode", "storage_grant_read": True},
                {
                    "id": 2,
                    "node_type": "AgentNode",
                    "surface_list": [shared.pk],
                    "inline_surface": None,
                },
            ]
        },
    )

    def state():
        return (
            world.list_rows(code_node),
            world.own_rows(agent),
            world.surface_rows(shared),
            type(version).objects.get(pk=version.pk).snapshot,
            world.model("tables", "NodeStorageAccessList").objects.count(),
            world.model("agents", "AgentInlineSurface").objects.count(),
        )

    world.migrate()
    first = state()
    world.migrate()

    assert state() == first


def test_no_machine_loses_a_file_action(world):
    flow = world.flow("reports/", "notes.txt", "data/a.csv")
    code_node = world.node("PythonNode", flow, storage_grant_read=True, storage_grant_delete=True)
    cdt = world.node(
        "ClassificationDecisionTableNode",
        flow,
        pre_storage_grant_write=True,
        post_storage_grant_read=True,
    )
    extractor = world.node("FileExtractorNode", flow)
    shared = world.surface(
        "Shared",
        {
            "reports/q1.csv": allow("can_view"),
            "secret.txt": allow("can_view", "can_edit"),
            "data/": allow("can_list"),
            "notes.txt": allow("can_view", deny=("can_delete",)),
        },
    )
    tools = world.surface("Tools", {"reports/": allow("can_view")}, storage_tool=True)
    archive = world.surface(
        "Archive", {"notes.txt": allow("can_list"), "archive/": allow("can_view")}
    )
    task = world.agent_node(
        "TaskNode",
        flow,
        [shared],
        own_rows={"notes.txt": allow("can_edit"), "x.txt": allow("can_view")},
    )
    agent = world.agent_node("AgentNode", flow, [tools, archive])
    attached = ["reports/", "notes.txt", "data/a.csv"]

    before = {
        "code": _code_reach(attached, ("read", "delete")),
        "cdt pre": _code_reach(attached, ("write",)),
        "cdt post": _code_reach(attached, ("read",)),
        "extractor": _code_reach(attached, ("read",)),
        "task": _agent_reach_before(world, task, attached, storage_tool=False),
        "agent": _agent_reach_before(world, agent, attached, storage_tool=True),
    }
    assert all(before.values())

    world.migrate()

    after = {
        "code": _reach(world.list_rows(code_node)),
        "cdt pre": _reach(world.list_rows(cdt, "pre_storage_access_list")),
        "cdt post": _reach(world.list_rows(cdt, "post_storage_access_list")),
        "extractor": _reach(world.list_rows(extractor)),
        "task": _reach(_machine_rows(world, task)),
        "agent": _reach(_machine_rows(world, agent)),
    }
    for machine, reached in before.items():
        assert reached <= after[machine], machine


def _code_reach(attached, grants):
    return {
        (path, flag) for path in attached for grant in grants for flag in ACTION_OF_GRANT[grant]
    }


def _agent_reach_before(world, node, attached, *, storage_tool):
    """What the agent reached before: surface rows inside the attachments, every action for a storage tool."""
    combined = {}
    for surface in node.surface_list.all():
        for path, flags in world.surface_rows(surface).items():
            combined.setdefault(path, []).append(flags)
    for path, flags in (world.own_rows(node) or {}).items():
        combined.setdefault(path, []).append(flags)
    reached = set()
    for path, flag_sets in combined.items():
        flags = {flag: _strongest(flag_set[flag] for flag_set in flag_sets) for flag in FLAGS}
        inside = path in attached or any(a.endswith("/") and path.startswith(a) for a in attached)
        if inside and "allow" in flags.values():
            reached |= {(path, flag) for flag in FLAGS if storage_tool or flags[flag] == "allow"}
    return reached


def _strongest(values):
    values = set(values)
    return "deny" if "deny" in values else "allow" if "allow" in values else "unset"


def _machine_rows(world, node):
    rows = []
    for surface in node.surface_list.all():
        rows.extend(world.surface_rows(surface).items())
    rows.extend((world.own_rows(node) or {}).items())
    return rows


def _reach(rows):
    """Every (row path, flag) a credential built from `rows` allows: a folder covers its contents, deny wins."""
    rows = list(rows.items()) if isinstance(rows, dict) else list(rows or ())

    def covers(row_path, path):
        return row_path == path or (row_path.endswith("/") and path.startswith(row_path))

    return {
        (path, flag)
        for path, _ in rows
        for flag in FLAGS
        if any(flags[flag] == "allow" and covers(row_path, path) for row_path, flags in rows)
        and not any(flags[flag] == "deny" and covers(row_path, path) for row_path, flags in rows)
    }


@pytest.mark.django_db(transaction=True)
def test_migrating_from_0309_converts_the_flags(restore_latest_schema):
    MigrationExecutor(connection).migrate([BEFORE])
    world = World(MigrationLoader(None, ignore_no_migrations=True).project_state(BEFORE).apps)
    node = world.node("PythonNode", world.flow("reports/"), storage_grant_write=True)

    MigrationExecutor(connection).migrate([MIGRATION])

    assert world.list_rows(node) == {"reports/": allow("can_edit")}
