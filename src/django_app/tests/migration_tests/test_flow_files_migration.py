"""Upgrading from `developer` turns flow attachments and node boxes into Flow files and picks.

On `developer` a flow has attached files and folders. Each code slot (Python, Webhook
Trigger, decision table pre code and post code) has Read / Write / Delete boxes that apply
to every attachment of its flow; File Extractor and Audio nodes read every attachment; an
agent or task node reaches the rows of its surfaces that lie inside the attachments, and a
Python tool of such a node (every one uses storage) every action on them. After the upgrade each attachment
is a row of the flow's Flow files holding at least the actions those machines used (a row
decides its item alone, so a row inside another holds at least what the outer one holds,
and a folder a machine viewed also lists, as View on a folder listed it), every
slot with a box and every File Extractor and Audio node picks every row of its flow, and
stored flow versions hold the same, their rows widened by what the version's own boxes had
(a restore never gives less than the version had); a slot without a box picks nothing.

The three losses the owner accepted (an explicit deny in a storage tool's surfaces now
applies to the tool, the run-wide storage account of a run is closed, an attachment to a
binned file gives nothing) are outside the "no machine loses an action" rule, so no test
here pins them.

Moving the schema costs tens of seconds, so the module moves the database once: back to
the `developer` state, where every case builds its data with that state's models; forward
through the conversion, which then runs a second time; then to the latest state. Each test
reads its own case with the models of the state it reads.
"""

import uuid
from dataclasses import dataclass

import pytest
from django.core.management import call_command
from django.db import connection
from django.db.migrations import RunPython
from django.db.migrations.executor import MigrationExecutor

from rbac.models.enums import Permission

FLOW_FILES_MIGRATIONS = [
    ("tables", "0326_graph_storage_file_permission"),
    ("tables", "0327_flow_files_from_attachments"),
    ("tables", "0328_remove_node_storage_grant_flags"),
]
CONVERSION = FLOW_FILES_MIGRATIONS[1]

ACTION_BITS = {
    "list": Permission.LIST,
    "read": Permission.READ,
    "update": Permission.UPDATE,
    "delete": Permission.DELETE,
}
EVERY_ACTION = set(ACTION_BITS)
FLAGS = ("can_list", "can_view", "can_edit", "can_delete")

PICKS = "graph_storage_file_permissions"
PRE_PICKS = "pre_graph_storage_file_permissions"
POST_PICKS = "post_graph_storage_file_permissions"
FLOW_FILES_KEY = "storage_file_permissions"
SLOTS = (
    ("PythonNode", PICKS),
    ("WebhookTriggerNode", PICKS),
    ("ClassificationDecisionTableNode", PRE_PICKS),
    ("ClassificationDecisionTableNode", POST_PICKS),
    ("FileExtractorNode", PICKS),
    ("AudioTranscriptionNode", PICKS),
)
AGENT_NODE_MODELS = ("TaskNode", "AgentNode")
# Node model -> (its local surface model, the surface's field to the node, the row model,
# the row's field to the surface).
LOCAL_SURFACES = {
    "TaskNode": ("InlineSurface", "task_node", "InlineSurfaceStorageItem", "inline_surface"),
    "AgentNode": (
        "AgentInlineSurface",
        "agent_node",
        "AgentInlineSurfaceStorageItem",
        "agent_inline_surface",
    ),
}

pytestmark = pytest.mark.django_db


def allow(*flags):
    """Surface row flags: the named ones allowed, the rest unset."""
    return {flag: "allow" if flag in flags else "unset" for flag in FLAGS}


class DeveloperWorld:
    """One organization's files, flows, nodes and surfaces, stored as `developer` stores them."""

    def __init__(self, apps):
        self.apps = apps
        self.org = self.model("rbac", "Organization").objects.create(name=_unique("Flow files"))
        self.files = {}

    def model(self, app_label, name):
        return self.apps.get_model(app_label, name)

    def file(self, path):
        if path not in self.files:
            name = path.rstrip("/").rsplit("/", 1)[-1]
            self.files[path] = self.model("tables", "StorageFile").objects.create(
                org=self.org,
                path=path,
                name=name,
                item_type="folder" if path.endswith("/") else "file",
                parent_path=path.rstrip("/")[: -len(name)],
            )
        return self.files[path]

    def flow(self, *attached):
        graph = self.model("tables", "Graph").objects.create(name=_unique("Flow"), org=self.org)
        for path in attached:
            self.model("tables", "GraphStorageFile").objects.create(
                graph=graph, storage_file=self.file(path)
            )
        return graph

    def node(self, model_name, flow, **fields):
        """A node of `flow`; `fields` set its boxes (`storage_grant_read`, `pre_storage_grant_write`, ...)."""
        if model_name in ("PythonNode", "WebhookTriggerNode"):
            fields["python_code"] = self._code()
        if model_name == "ClassificationDecisionTableNode":
            fields["pre_python_code"] = self._code()
            fields["post_python_code"] = self._code()
        return self.model("tables", model_name).objects.create(
            graph=flow, node_name=_unique(model_name), **fields
        )

    def surface(self, rows, *, storage_tool=False):
        """A shared surface with `{path: flags}` rows, connecting an allowed python tool when asked."""
        surface = self.model("agents", "Surface").objects.create(
            org=self.org, name=_unique("Surface")
        )
        for path, flags in rows.items():
            self.model("agents", "SurfaceStorageItem").objects.create(
                surface=surface, storage_file=self.file(path), **flags
            )
        if storage_tool:
            tool = self.model("tools", "PythonCodeTool").objects.create(
                org=self.org,
                name=_unique("Tool"),
                description="",
                python_code=self._code(),
            )
            self.model("agents", "SurfacePythonTool").objects.create(
                surface=surface, python_tool=tool, mode="allow"
            )
        return surface

    def agent_node(self, model_name, flow, surfaces, local_rows=None):
        node = self.node(model_name, flow)
        node.surface_list.set(surfaces)
        if local_rows is not None:
            surface_model, node_field, row_model, surface_field = LOCAL_SURFACES[model_name]
            local_surface = self.model("agents", surface_model).objects.create(
                **{node_field: node}
            )
            for path, flags in local_rows.items():
                self.model("agents", row_model).objects.create(
                    **{surface_field: local_surface}, storage_file=self.file(path), **flags
                )
        return node

    def version(self, flow, snapshot):
        return self.model("tables", "GraphVersion").objects.create(
            graph=flow, org=self.org, name=_unique("Version"), snapshot=snapshot
        )

    def _code(self):
        return self.model("tables", "PythonCode").objects.create(code="x")


def _unique(prefix):
    return f"{prefix} {uuid.uuid4().hex[:8]}"


class FlowFilesReader:
    """Flow files, picks and local surfaces, read with the models of one migration state."""

    def __init__(self, apps):
        self.apps = apps

    def model(self, app_label, name):
        return self.apps.get_model(app_label, name)

    def rows(self, flow):
        """The flow's rows: {path: action codes}."""
        return {
            path: _actions(permissions)
            for path, permissions in self.model("tables", "GraphStorageFilePermission")
            .objects.filter(graph_id=flow.pk)
            .values_list("storage_file__path", "permissions")
        }

    def picked_paths(self, node, field=PICKS):
        node = self.model("tables", type(node).__name__).objects.get(pk=node.pk)
        return set(getattr(node, field).values_list("storage_file__path", flat=True))

    def local_rows(self, node):
        """The node's local surface rows: {path: flags}; None without a local surface."""
        model_name = type(node).__name__
        surface_model, node_field, row_model, surface_field = LOCAL_SURFACES[model_name]
        local_surface = (
            self.model("agents", surface_model)
            .objects.filter(**{f"{node_field}_id": node.pk})
            .first()
        )
        if local_surface is None:
            return None
        return {
            row.storage_file.path: {flag: getattr(row, flag) for flag in FLAGS}
            for row in self.model("agents", row_model)
            .objects.filter(**{surface_field: local_surface})
            .select_related("storage_file")
        }

    def snapshot(self, version):
        return self.model("tables", "GraphVersion").objects.get(pk=version.pk).snapshot

    def everything(self):
        """Every row, pick, local surface and stored snapshot, to compare two runs."""

        def values(app_label, name, *fields, **filters):
            return sorted(
                self.model(app_label, name).objects.filter(**filters).values_list(*fields)
            )

        state = {
            "rows": values(
                "tables", "GraphStorageFilePermission", "graph_id", "storage_file_id", "permissions"
            ),
            "snapshots": list(
                self.model("tables", "GraphVersion")
                .objects.order_by("pk")
                .values_list("pk", "snapshot")
            ),
        }
        for model_name, field in SLOTS:
            state[f"{model_name}.{field}"] = values(
                "tables",
                model_name,
                "pk",
                f"{field}__storage_file",
                **{f"{field}__isnull": False},
            )
        for surface_model, node_field, row_model, surface_field in LOCAL_SURFACES.values():
            state[surface_model] = values("agents", surface_model, "pk", f"{node_field}_id")
            state[row_model] = values(
                "agents", row_model, f"{surface_field}_id", "storage_file_id", *FLAGS
            )
        return state


def _actions(permissions):
    return {action for action, bit in ACTION_BITS.items() if permissions & bit}


# ---- the cases, each built at the `developer` state ----


def read_and_write_slots(apps):
    world = DeveloperWorld(apps)
    flow = world.flow("shared.txt")
    return {
        "flow": flow,
        "reader": world.node("PythonNode", flow, storage_grant_read=True),
        "writer": world.node("WebhookTriggerNode", flow, storage_grant_write=True),
    }


def viewing_nodes(apps):
    world = DeveloperWorld(apps)
    built = {}
    for model_name in ("FileExtractorNode", "AudioTranscriptionNode"):
        flow = world.flow("inbox/", "brief.txt")
        built[model_name] = {"flow": flow, "node": world.node(model_name, flow)}
    return built


def agent_surfaces_inside_attachments(apps):
    built = {}
    for model_name in AGENT_NODE_MODELS:
        world = DeveloperWorld(apps)
        flow = world.flow("finance/", "plan.txt")
        surface = world.surface(
            {
                "finance/2026/": allow("can_view", "can_edit"),
                "plan.txt": allow("can_view", "can_delete"),
                "elsewhere.txt": allow(*FLAGS),
            }
        )
        node = world.agent_node(
            model_name, flow, [surface], local_rows={"finance/q1.csv": allow("can_list")}
        )
        built[model_name] = {"flow": flow, "node": node}
    return built


def storage_tools(apps):
    built = {}
    for model_name in AGENT_NODE_MODELS:
        world = DeveloperWorld(apps)
        flow = world.flow("reports/", "notes.txt")
        surface = world.surface(
            {
                "reports/q1.csv": allow("can_view"),
                "notes.txt": allow("can_list"),
                "outside.txt": allow("can_view"),
            },
            storage_tool=True,
        )
        built[model_name] = {"flow": flow, "node": world.agent_node(model_name, flow, [surface])}
    return built


def unused_attachment(apps):
    world = DeveloperWorld(apps)
    flow = world.flow("idle.txt")
    return {"flow": flow, "without_boxes": world.node("PythonNode", flow)}


def stored_versions(apps):
    world = DeveloperWorld(apps)
    flow = world.flow("reports/", "notes.txt")
    code = world.node("PythonNode", flow, storage_grant_read=True, storage_grant_write=True)
    reports, notes = world.file("reports/").pk, world.file("notes.txt").pk
    # The snapshot's boxes differ from the live nodes' on purpose: the decision table and
    # the File Extractor exist only in the version.
    snapshot = {
        "nodes": [
            {
                "id": code.pk,
                "node_type": "PythonNode",
                "node_name": code.node_name,
                "storage_grant_read": True,
                "storage_grant_write": False,
                "storage_grant_delete": False,
            },
            {
                "id": code.pk + 100_000,
                "node_type": "ClassificationDecisionTableNode",
                "node_name": "Classify",
                "pre_storage_grant_read": False,
                "pre_storage_grant_write": False,
                "pre_storage_grant_delete": False,
                "post_storage_grant_read": False,
                "post_storage_grant_write": True,
                "post_storage_grant_delete": False,
            },
            {"id": code.pk + 100_001, "node_type": "FileExtractorNode", "node_name": "Extract"},
        ],
        "edges": [],
    }
    unreadable = {"nodes": "not a list of nodes", "edges": []}
    # Every live slot of this flow only reads; the version's Python node wrote.
    widening_flow = world.flow("drafts.txt")
    reader = world.node("PythonNode", widening_flow, storage_grant_read=True)
    widening_snapshot = {
        "nodes": [
            {
                "id": reader.pk,
                "node_type": "PythonNode",
                "node_name": reader.node_name,
                "storage_grant_read": False,
                "storage_grant_write": True,
                "storage_grant_delete": False,
            }
        ],
        "edges": [],
    }
    return {
        "widening": {
            "flow": widening_flow,
            "file": world.file("drafts.txt").pk,
            "node": reader.pk,
            "version": world.version(widening_flow, widening_snapshot),
        },
        "files": {"reports": reports, "notes": notes},
        "code": code.pk,
        "decision_table": code.pk + 100_000,
        "extractor": code.pk + 100_001,
        "version": world.version(flow, snapshot),
        "unreadable": world.version(flow, unreadable),
        "unreadable_snapshot": unreadable,
    }


def mixed_flow(apps):
    world = DeveloperWorld(apps)
    attached = ("reports/", "notes.txt")
    flow = world.flow(*attached)
    python = world.node("PythonNode", flow, storage_grant_read=True, storage_grant_delete=True)
    webhook = world.node("WebhookTriggerNode", flow, storage_grant_write=True)
    decision_table = world.node(
        "ClassificationDecisionTableNode",
        flow,
        pre_storage_grant_read=True,
        post_storage_grant_write=True,
    )
    extractor = world.node("FileExtractorNode", flow)
    return {
        "flow": flow,
        "attached": attached,
        # What each slot could do on every attachment on `developer`:
        # Read = List + View, Write = Edit, Delete = Delete; File Extractor = List + View.
        "had": [
            (python, PICKS, {"list", "read", "delete"}),
            (webhook, PICKS, {"update"}),
            (decision_table, PRE_PICKS, {"list", "read"}),
            (decision_table, POST_PICKS, {"update"}),
            (extractor, PICKS, {"list", "read"}),
        ],
    }


def nested_attachments(apps):
    """`a/` and `a/x.txt` both attached; an agent's surface gives View and Edit on `a/`.

    The same for a stored version: its flow attaches `b/` and `b/y.txt`, only the version
    holds the agent node.
    """
    world = DeveloperWorld(apps)
    flow = world.flow("a/", "a/x.txt")
    world.agent_node("AgentNode", flow, [world.surface({"a/": allow("can_view", "can_edit")})])
    version_flow = world.flow("b/", "b/y.txt")
    surface = world.surface({"b/": allow("can_view", "can_edit")})
    snapshot = {
        "nodes": [
            {
                "id": 1,
                "node_type": "AgentNode",
                "node_name": "Stored agent",
                "surface_list": [surface.pk],
            }
        ],
        "edges": [],
    }
    return {
        "flow": flow,
        "version": world.version(version_flow, snapshot),
        "inner_file": world.file("b/y.txt").pk,
    }


CASES = (
    read_and_write_slots,
    viewing_nodes,
    agent_surfaces_inside_attachments,
    storage_tools,
    unused_attachment,
    stored_versions,
    mixed_flow,
    nested_attachments,
)


# ---- moving the database ----


def _applied_state_apps():
    """The model state of exactly the migrations now applied, in every app."""
    loader = MigrationExecutor(connection).loader
    applied = [key for key in loader.applied_migrations if key in loader.graph.nodes]
    return loader.project_state(applied).apps


def _migrate(targets):
    MigrationExecutor(connection).migrate(targets)
    return _applied_state_apps()


def _back_to_the_developer_state():
    """Unapply the Flow files migrations and every migration after them, and nothing else.

    A list of targets cannot say this: the Flow files chain starts from two `tables` parents,
    each with other `tables` children that `developer` has applied, and Django rolls a target
    back through all its children in its app.
    """
    executor = MigrationExecutor(connection)
    graph, applied = executor.loader.graph, executor.loader.applied_migrations
    plan = [
        (graph.nodes[key], True)
        for key in graph.backwards_plan(FLOW_FILES_MIGRATIONS[0])
        if key in applied
    ]
    executor.migrate(None, plan=plan)
    return _applied_state_apps()


def _migrate_to_leaves():
    executor = MigrationExecutor(connection)
    return _migrate(executor.loader.graph.leaf_nodes())


def _run_the_conversion_again(apps):
    migration = MigrationExecutor(connection).loader.graph.nodes[CONVERSION]
    (conversion,) = [
        operation for operation in migration.operations if isinstance(operation, RunPython)
    ]
    with connection.schema_editor() as schema_editor:
        conversion.code(apps, schema_editor)


def _back_to_the_latest_state_without_the_data():
    _migrate_to_leaves()
    call_command("flush", "--noinput")


@dataclass
class Upgrade:
    """What each case built, the upgraded state, and the state after each run of the conversion."""

    cases: dict
    upgraded: FlowFilesReader
    after_first_run: dict
    after_second_run: dict


@pytest.fixture(scope="module")
def upgrade(django_db_setup, django_db_blocker):
    with django_db_blocker.unblock():
        # Moving migrations and flushing must never reach a real database.
        assert connection.settings_dict["NAME"].startswith("test_"), "not on the test database"
        graph_nodes = MigrationExecutor(connection).loader.graph.nodes
        missing = [node for node in FLOW_FILES_MIGRATIONS if node not in graph_nodes]
        assert not missing, f"the flow files migrations are missing: {missing}"
        try:
            developer_apps = _back_to_the_developer_state()
            cases = {build: build(developer_apps) for build in CASES}
            converted = FlowFilesReader(_migrate([CONVERSION]))
            after_first_run = converted.everything()
            _run_the_conversion_again(converted.apps)
            after_second_run = converted.everything()
            result = Upgrade(
                cases, FlowFilesReader(_migrate_to_leaves()), after_first_run, after_second_run
            )
        except BaseException:
            _back_to_the_latest_state_without_the_data()
            raise
    yield result
    with django_db_blocker.unblock():
        _back_to_the_latest_state_without_the_data()


# ---- the tests ----


def test_read_and_write_slots_share_one_row_with_list_view_and_edit(upgrade):
    case = upgrade.cases[read_and_write_slots]

    assert upgrade.upgraded.rows(case["flow"]) == {"shared.txt": {"list", "read", "update"}}
    assert upgrade.upgraded.picked_paths(case["reader"]) == {"shared.txt"}
    assert upgrade.upgraded.picked_paths(case["writer"]) == {"shared.txt"}


@pytest.mark.parametrize("model_name", ["FileExtractorNode", "AudioTranscriptionNode"])
def test_a_viewing_node_picks_every_row_and_its_attachments_get_list_and_view(
    upgrade, model_name
):
    case = upgrade.cases[viewing_nodes][model_name]

    assert upgrade.upgraded.rows(case["flow"]) == {
        "inbox/": {"list", "read"},
        "brief.txt": {"list", "read"},
    }
    assert upgrade.upgraded.picked_paths(case["node"]) == {"inbox/", "brief.txt"}


@pytest.mark.parametrize("model_name", AGENT_NODE_MODELS)
def test_agent_surface_rows_inside_an_attachment_keep_every_action(upgrade, model_name):
    case = upgrade.cases[agent_surfaces_inside_attachments][model_name]

    rows = upgrade.upgraded.rows(case["flow"])
    # Only attachments become rows: a surface row outside them gains nothing.
    assert set(rows) == {"finance/", "plan.txt"}
    # finance/2026/ (View, Edit) in the shared surface and finance/q1.csv (List) in the
    # local one lie inside finance/.
    assert {"list", "read", "update"} <= rows["finance/"]
    assert {"read", "delete"} <= rows["plan.txt"]
    # Without a storage tool the local surface is left as it was: the flow caps the agent.
    assert upgrade.upgraded.local_rows(case["node"]) == {"finance/q1.csv": allow("can_list")}


@pytest.mark.parametrize("model_name", AGENT_NODE_MODELS)
def test_a_storage_tool_keeps_every_action_through_the_local_surface(upgrade, model_name):
    case = upgrade.cases[storage_tools][model_name]

    assert upgrade.upgraded.local_rows(case["node"]) == {
        "reports/q1.csv": allow(*FLAGS),
        "notes.txt": allow(*FLAGS),
    }
    assert upgrade.upgraded.rows(case["flow"]) == {
        "reports/": EVERY_ACTION,
        "notes.txt": EVERY_ACTION,
    }


def test_an_attachment_nothing_used_gets_list_and_view(upgrade):
    case = upgrade.cases[unused_attachment]

    assert upgrade.upgraded.rows(case["flow"]) == {"idle.txt": {"list", "read"}}
    # A slot without a box had no file access: it picks nothing.
    assert upgrade.upgraded.picked_paths(case["without_boxes"]) == set()


def test_a_second_run_of_the_conversion_changes_nothing(upgrade):
    assert upgrade.after_first_run["rows"], "the first run wrote no rows to compare"
    assert upgrade.after_second_run == upgrade.after_first_run


def test_a_stored_version_gets_the_rows_and_each_node_its_picks(upgrade):
    case = upgrade.cases[stored_versions]
    reports, notes = case["files"]["reports"], case["files"]["notes"]

    snapshot = upgrade.upgraded.snapshot(case["version"])

    assert sorted(
        (row["storage_file"], sorted(row["actions"])) for row in snapshot[FLOW_FILES_KEY]
    ) == sorted(
        [(reports, ["list", "read", "update"]), (notes, ["list", "read", "update"])]
    )
    nodes = {node["id"]: node for node in snapshot["nodes"]}
    every_row = sorted([reports, notes])
    assert sorted(nodes[case["code"]][PICKS]) == every_row
    assert sorted(nodes[case["decision_table"]][POST_PICKS]) == every_row
    # Present and empty: a restore then gives the slot no picks, not the live node's.
    assert nodes[case["decision_table"]][PRE_PICKS] == []
    assert sorted(nodes[case["extractor"]][PICKS]) == every_row
    assert upgrade.upgraded.snapshot(case["unreadable"]) == case["unreadable_snapshot"]


def test_a_stored_version_keeps_the_actions_its_own_boxes_had(upgrade):
    case = upgrade.cases[stored_versions]["widening"]

    snapshot = upgrade.upgraded.snapshot(case["version"])

    assert upgrade.upgraded.rows(case["flow"]) == {"drafts.txt": {"list", "read"}}
    assert [
        (row["storage_file"], sorted(row["actions"])) for row in snapshot[FLOW_FILES_KEY]
    ] == [(case["file"], ["list", "read", "update"])]
    (node,) = snapshot["nodes"]
    assert (node["id"], node[PICKS]) == (case["node"], [case["file"]])


def test_an_inner_attachment_keeps_what_the_attachment_around_it_gives(upgrade):
    case = upgrade.cases[nested_attachments]

    rows = upgrade.upgraded.rows(case["flow"])
    snapshot = upgrade.upgraded.snapshot(case["version"])

    # The nearest row decides: `a/x.txt` is decided by its own row alone.
    assert {"read", "update"} <= rows["a/x.txt"]
    stored_actions = {row["storage_file"]: set(row["actions"]) for row in snapshot[FLOW_FILES_KEY]}
    assert {"read", "update"} <= stored_actions[case["inner_file"]]


def test_a_folder_an_agent_could_view_can_also_be_listed(upgrade):
    case = upgrade.cases[nested_attachments]

    # View on a folder listed it; it no longer does, so the agent needs List from the flow.
    assert {"list", "read", "update"} <= upgrade.upgraded.rows(case["flow"])["a/"]


def test_no_machine_loses_an_action(upgrade):
    case = upgrade.cases[mixed_flow]
    rows = upgrade.upgraded.rows(case["flow"])

    for node, field, had in case["had"]:
        picked = upgrade.upgraded.picked_paths(node, field)
        for path in case["attached"]:
            machine = f"{type(node).__name__}.{field} on {path}"
            assert path in picked, machine
            assert had <= rows[path], machine
