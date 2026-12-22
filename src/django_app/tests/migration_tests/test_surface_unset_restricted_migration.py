"""The surface file access migration keeps every agent's access when "unset" stops giving.

Before it, a file or folder without an allow of its own was reached through any folder row
above it that allowed the action, and a deny anywhere above, in any surface of the agent,
closed it; View on a folder also listed it. After it, an item's own row decides, else the
nearest folder row above it, and only allow gives. The migration rewrites the rows of the
three surface row tables so each item resolves as it did:

1. each flag of a row takes the strongest value (deny > allow > unset) of the row and the
   folder rows above it in its surface;
2. a folder row whose View ends denied gets List denied;
3. a folder row whose View ends allowed, List not denied, gets List allowed;
4. List on a file row stays as stored.

A live row is raised by live rows only; a binned row by live rows and by binned rows of its
own bin batch, so a binned folder never opens a new file at its path.

Moving the schema costs time, so the module moves the database once: back to the state
before the migration, where the rows are built; forward through it; then to the latest state.
"""

import uuid
from dataclasses import dataclass

import pytest
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from tables.services.machine_file_access.file_access_resolution import (
    merge_surfaces,
    resolve_list,
)

# The migration under test; its name is set by the migration itself.
MIGRATION = ("agents", "0029_surface_file_access_unset_restricted")

FLAGS = ("can_list", "can_view", "can_edit", "can_delete")
LIVE = None
FIRST_BATCH, SECOND_BATCH = "first bin batch", "second bin batch"

# Row model -> how to make one surface holding its rows: the surface model, the node model it
# belongs to (None for a shared surface), the surface's field to the node, the row's field to
# the surface.
ROW_TABLES = {
    "SurfaceStorageItem": ("Surface", None, None, "surface"),
    "InlineSurfaceStorageItem": ("InlineSurface", "TaskNode", "task_node", "inline_surface"),
    "AgentInlineSurfaceStorageItem": (
        "AgentInlineSurface",
        "AgentNode",
        "agent_node",
        "agent_inline_surface",
    ),
}

# The mark makes pytest-django create the test database even when this module runs alone;
# without it the connection stays on the real database.
pytestmark = pytest.mark.django_db


def flags(listing="unset", view="unset", edit="unset", delete="unset"):
    return {"can_list": listing, "can_view": view, "can_edit": edit, "can_delete": delete}


# One surface's rows before the migration and after it, keyed by (path, bin batch).
ONE_SURFACE = {
    # Step 1: an unset row under an allowing folder gets the allow; under a denying folder
    # it gets the deny, and so does an allow (the deny above closed it in every surface).
    ("docs/", LIVE): (flags(view="allow", edit="deny"), flags("allow", "allow", "deny")),
    ("docs/a.txt", LIVE): (flags(), flags(view="allow", edit="deny")),
    ("docs/b.txt", LIVE): (flags(edit="allow"), flags(view="allow", edit="deny")),
    # Step 1 then step 3: a folder that gets View from above also lists.
    ("docs/sub/", LIVE): (flags(), flags("allow", "allow", "deny")),
    # Step 2: View denied closed listing; step 1: the file under it stays closed; step 4: its
    # List is left as stored, although the folder above allowed List.
    ("closed/", LIVE): (flags(listing="allow", view="deny"), flags("deny", "deny")),
    ("closed/c.txt", LIVE): (flags(), flags(view="deny")),
    # Bin batches: an old folder `gone/`, binned with a.txt; b.txt binned on its own; a new
    # live folder at the same path with a live c.txt.
    ("gone/", FIRST_BATCH): (flags(view="allow"), flags("allow", "allow")),
    ("gone/a.txt", FIRST_BATCH): (flags(), flags(view="allow", edit="allow")),
    ("gone/b.txt", SECOND_BATCH): (flags(), flags(edit="allow")),
    ("gone/", LIVE): (flags(edit="allow"), flags(edit="allow")),
    ("gone/c.txt", LIVE): (flags(), flags(edit="allow")),
}

# Two shared surfaces of one agent, and what the agent reached on each item before the
# migration: per item and action, any deny at or above it in any surface closed it, else any
# allow at or above it gave it; View or List on a folder listed it, a deny of either closed
# listing. A folder's "list" says whether it could be listed.
TWO_SURFACES = (
    {
        "proj/": flags(listing="allow", view="allow"),
        "proj/notes.txt": flags(),
        "proj/inner/": flags(view="deny"),
    },
    {
        "proj/notes.txt": flags(edit="allow"),
        "proj/inner/x.txt": flags(view="allow", edit="allow"),
        "proj/": flags(delete="deny"),
    },
)
REACHED_BEFORE = {
    "proj/": {"list", "read"},
    "proj/notes.txt": {"read", "write"},
    "proj/inner/": set(),
    "proj/inner/x.txt": {"write"},
    "proj/other.txt": {"read"},
}


def _unique(prefix):
    return f"{prefix} {uuid.uuid4().hex[:8]}"


class World:
    """One organization's files and surfaces, stored with the models of one migration state."""

    def __init__(self, apps):
        self.apps = apps
        self.org = self.model("rbac", "Organization").objects.create(
            name=_unique("Unset is not allowed")
        )
        self.flow = self.model("tables", "Graph").objects.create(name=_unique("Flow"), org=self.org)
        self.files = {}
        self.batches = {FIRST_BATCH: uuid.uuid4(), SECOND_BATCH: uuid.uuid4()}

    def model(self, app_label, name):
        return self.apps.get_model(app_label, name)

    def _bin_fields(self, batch):
        if batch is LIVE:
            return {}
        return {
            "active": False,
            "soft_deleted_at": timezone.now(),
            "soft_delete_batch": self.batches[batch],
        }

    def file(self, path, batch=LIVE):
        if (path, batch) not in self.files:
            name = path.rstrip("/").rsplit("/", 1)[-1]
            self.files[path, batch] = self.model("tables", "StorageFile").objects.create(
                org=self.org,
                path=path,
                name=name,
                item_type="folder" if path.endswith("/") else "file",
                parent_path=path.rstrip("/")[: -len(name)],
                **self._bin_fields(batch),
            )
        return self.files[path, batch]

    def surface(self, row_model, rows):
        """One surface of `row_model`'s table with `{(path, batch): flags}` rows; their pks by key."""
        surface_model, node_model, node_field, surface_field = ROW_TABLES[row_model]
        if node_model is None:
            owner = {"org": self.org, "name": _unique("Surface")}
        else:
            node = self.model("tables", node_model).objects.create(
                graph=self.flow, node_name=_unique(node_model)
            )
            owner = {node_field: node}
        surface = self.model("agents", surface_model).objects.create(**owner)
        return {
            (path, batch): self.model("agents", row_model)
            .objects.create(
                **{surface_field: surface},
                storage_file=self.file(path, batch),
                **row_flags,
                **self._bin_fields(batch),
            )
            .pk
            for (path, batch), row_flags in rows.items()
        }


def _stored_flags(apps, row_model, row_ids):
    """`{key: flags}` of the rows with these pks, binned ones included."""
    by_pk = {
        pk: dict(zip(FLAGS, values, strict=True))
        for pk, *values in apps.get_model("agents", row_model)
        .objects.filter(pk__in=row_ids.values())
        .values_list("pk", *FLAGS)
    }
    return {key: by_pk[pk] for key, pk in row_ids.items()}


# ---- moving the database ----


def _applied_state_apps():
    loader = MigrationExecutor(connection).loader
    applied = [key for key in loader.applied_migrations if key in loader.graph.nodes]
    return loader.project_state(applied).apps


def _before_the_migration():
    """Unapply the migration and whatever depends on it, and nothing else."""
    executor = MigrationExecutor(connection)
    graph, applied = executor.loader.graph, executor.loader.applied_migrations
    plan = [(graph.nodes[key], True) for key in graph.backwards_plan(MIGRATION) if key in applied]
    executor.migrate(None, plan=plan)
    return _applied_state_apps()


def _through_the_migration():
    MigrationExecutor(connection).migrate([MIGRATION])
    return _applied_state_apps()


def _back_to_the_latest_state_without_the_data():
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())
    call_command("flush", "--noinput")


@dataclass
class Migrated:
    """Each row table's rows after the migration, and the two surfaces' rows as entries."""

    one_surface_by_table: dict
    two_surfaces: list


@pytest.fixture(scope="module")
def migrated(django_db_setup, django_db_blocker):
    with django_db_blocker.unblock():
        # Moving migrations and flushing must never reach a real database.
        assert connection.settings_dict["NAME"].startswith("test_"), "not on the test database"
        assert MIGRATION in MigrationExecutor(connection).loader.graph.nodes, (
            f"the migration is missing: {MIGRATION}"
        )
        try:
            world = World(_before_the_migration())
            one_surface = {
                row_model: world.surface(
                    row_model, {key: before for key, (before, _) in ONE_SURFACE.items()}
                )
                for row_model in ROW_TABLES
            }
            two_surfaces = [
                world.surface(
                    "SurfaceStorageItem", {(path, LIVE): row for path, row in rows.items()}
                )
                for rows in TWO_SURFACES
            ]
            apps = _through_the_migration()
            result = Migrated(
                {
                    row_model: _stored_flags(apps, row_model, row_ids)
                    for row_model, row_ids in one_surface.items()
                },
                [_stored_flags(apps, "SurfaceStorageItem", row_ids) for row_ids in two_surfaces],
            )
        except BaseException:
            _back_to_the_latest_state_without_the_data()
            raise
    yield result
    with django_db_blocker.unblock():
        _back_to_the_latest_state_without_the_data()


# ---- the tests ----


@pytest.mark.parametrize("row_model", list(ROW_TABLES))
def test_each_row_is_rewritten_to_what_it_resolved_to(migrated, row_model):
    assert migrated.one_surface_by_table[row_model] == {
        key: after for key, (_, after) in ONE_SURFACE.items()
    }


def test_an_agent_with_two_surfaces_reaches_exactly_what_it_reached(migrated):
    item_types = {
        path: "folder" if path.endswith("/") else "file" for path in REACHED_BEFORE
    }
    resolved = merge_surfaces(
        [
            resolve_list(
                [
                    (path, item_types[path], *(row[flag] for flag in FLAGS))
                    for (path, _), row in rows.items()
                ],
                at_paths=item_types.items(),
            )
            for rows in migrated.two_surfaces
        ]
    )

    reached = {
        path: {action for action, value in resolved[path].values.items() if value == "allow"}
        - ({"list"} if item_type == "file" else set())
        for path, item_type in item_types.items()
    }
    assert reached == REACHED_BEFORE
