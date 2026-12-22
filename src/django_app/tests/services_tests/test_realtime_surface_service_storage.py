"""
Coverage for RealtimeSurfaceService's file access resolution.

These tests pin down, through resolve():
- which surfaces count (default surfaces of place ALL or REALTIME, plus owned surfaces)
- which granted files reach the tool (the allow-flag inclusion rule, own org only)
- each surface resolved alone, then merged: a deny closes, an unset row gives way to
  another surface's allow
- the wiring into the resolved tool's PythonCodeToolData
"""

from __future__ import annotations

import pytest

from agents.models import AgentDefinition, Surface
from agents.models.agent_models import AgentDefaultSurface, SurfacePlace
from agents.models.surface_models import SurfacePythonTool, SurfaceStorageItem, ToolMode
from tables.models.graph_models import StorageFile
from tables.models.python_models import PythonCode
from rbac.models import Organization
from src.shared.models.storage_scope import StorageAction
from tables.services.converter_service import ConverterService
from realtime.services.realtime_surface_service import RealtimeSurfaceService
from tools.models import PythonCodeTool


@pytest.fixture
def org(db):
    return Organization.objects.create(name="realtime-surface-storage-org")


@pytest.fixture
def agent_definition(db, org):
    return AgentDefinition.objects.create(
        org=org,
        name="realtime-surface-storage-agent",
        instruction_list=[{"name": "Instruction_1.md", "content": "do things"}],
    )


@pytest.fixture
def surface(db, org):
    return Surface.objects.create(org=org, name="realtime-surface-storage-surface", instructions="")


def _python_tool(org, name: str) -> PythonCodeTool:
    code = PythonCode.objects.create(code="def main(**kw): return kw")
    return PythonCodeTool.objects.create(org=org, name=name, description="test", python_code=code)


def _resolve(agent_definition, surface, tool):
    SurfacePythonTool.objects.create(surface=surface, python_tool=tool, mode=ToolMode.ALLOW)
    AgentDefaultSurface.objects.create(agent_definition=agent_definition, surface=surface, place=SurfacePlace.REALTIME)
    return RealtimeSurfaceService(converter_service=ConverterService()).resolve(agent_definition)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("grants", "expected_paths"),
    [
        ([{"path": "notes/b.txt", "can_list": "deny", "can_view": "allow"}], ["notes/b.txt"]),
        # Any ALLOW flag among list/view/edit/delete qualifies a file; unset or deny alone does not.
        ([{"path": "a.txt"}], None),
        ([], None),
        ([{"path": "c.txt", "can_view": "deny"}], None),
        # Another org's file never reaches the tool, even when the surface names it.
        (
            [{"path": "own/own.txt", "can_view": "allow"}, {"path": "foreign/foreign.txt", "can_view": "allow", "foreign": True}],
            ["own/own.txt"],
        ),
    ],
    ids=["allow-flag", "only-unset-flags", "nothing-granted", "deny-only", "foreign-org-file"],
)
def test_a_tool_gets_storage_only_on_the_files_the_surface_allows(agent_definition, surface, org, grants, expected_paths):
    foreign_org = Organization.objects.create(name="realtime-surface-storage-foreign-org")
    for grant in grants:
        flags = {name: grant[name] for name in ("can_list", "can_view", "can_edit", "can_delete") if name in grant}
        storage_file = StorageFile.objects.create(
            org=foreign_org if grant.get("foreign") else org, name=grant["path"].rsplit("/", 1)[-1], path=grant["path"]
        )
        SurfaceStorageItem.objects.create(surface=surface, storage_file=storage_file, **flags)
    tool = _python_tool(org, "realtime-surface-storage-py-tool")

    (resolved,) = _resolve(agent_definition, surface, tool).tools
    python_code = resolved.data.python_code
    if expected_paths is None:
        # Nothing usable granted: the tool is still resolved (the chat starts), without storage.
        assert (python_code.use_storage, python_code.storage_allowed_paths, python_code.storage_org_prefix) == (
            False, None, None,
        )
        # org_id does not depend on storage: it is always the agent-definition's own org.
        assert python_code.org_id == org.pk
        return
    assert (python_code.use_storage, python_code.storage_allowed_paths) == (True, expected_paths)
    # The prefix and org always come from the agent's own org.
    assert (python_code.storage_org_prefix, python_code.org_id) == (f"org_{org.pk}", org.pk)


@pytest.mark.django_db
def test_realtime_chat_uses_default_and_owned_surfaces(agent_definition, surface, org):
    def surface_granting(path: str, **surface_fields) -> Surface:
        granting = Surface.objects.create(org=org, name=f"surface for {path}", instructions="", **surface_fields)
        storage_file = StorageFile.objects.create(org=org, name=path, path=path)
        SurfaceStorageItem.objects.create(surface=granting, storage_file=storage_file, can_view="allow")
        return granting

    for place in (SurfacePlace.ALL, SurfacePlace.REALTIME, SurfacePlace.FLOW):
        AgentDefaultSurface.objects.create(
            agent_definition=agent_definition, surface=surface_granting(f"{place}.txt"), place=place
        )
    surface_granting("owned.txt", owner_agent=agent_definition)

    resolution = _resolve(agent_definition, surface, _python_tool(org, "realtime-surfaces-py-tool"))

    expected_paths = sorted([f"{SurfacePlace.ALL}.txt", f"{SurfacePlace.REALTIME}.txt", "owned.txt"])
    assert [entry.path for entry in resolution.storage_access.entries] == expected_paths
    (resolved,) = resolution.tools
    assert resolved.data.python_code.storage_allowed_paths == expected_paths
    assert resolved.data.python_code.storage_access_key == resolution.storage_access.key


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("theory_view", "expected_entries"),
    [
        ("unset", [("general_folder/", {StorageAction.READ}, set())]),
        (
            "deny",
            [
                ("general_folder/", {StorageAction.READ}, set()),
                ("general_folder/theory.txt", set(), {StorageAction.READ}),
            ],
        ),
    ],
    ids=["unset-leaves-the-other-surfaces-allow", "deny-closes-it"],
)
def test_realtime_chat_resolves_each_surface_alone_before_merging(
    agent_definition, surface, org, theory_view, expected_entries
):
    folder = StorageFile.objects.create(
        org=org, name="general_folder", path="general_folder/", item_type="folder"
    )
    theory = StorageFile.objects.create(org=org, name="theory.txt", path="general_folder/theory.txt")
    SurfaceStorageItem.objects.create(surface=surface, storage_file=folder, can_view="allow")
    owned = Surface.objects.create(
        org=org, name="theory rows", instructions="", owner_agent=agent_definition
    )
    SurfaceStorageItem.objects.create(surface=owned, storage_file=theory, can_view=theory_view)

    resolution = _resolve(agent_definition, surface, _python_tool(org, "realtime-per-surface-tool"))

    assert [
        (entry.path, entry.allowed_actions, entry.denied_actions)
        for entry in resolution.storage_access.entries
    ] == expected_entries
