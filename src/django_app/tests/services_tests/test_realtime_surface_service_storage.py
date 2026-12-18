"""
Coverage for RealtimeSurfaceService's file access resolution.

These tests pin down, through resolve():
- which surfaces count (default surfaces of place ALL or REALTIME, plus owned surfaces)
- which granted files reach the tool (the allow-flag inclusion rule, own org only)
- the wiring into the resolved tool's PythonCodeToolData
"""

from __future__ import annotations

import pytest

from agents.models import AgentDefinition, Surface
from agents.models.agent_models import AgentDefaultSurface, SurfacePlace
from agents.models.surface_models import SurfacePythonTool, SurfaceStorageItem, ToolMode
from tables.models.graph_models import StorageFile
from tables.models.python_models import PythonCode, PythonCodeTool
from rbac.models import Organization
from tables.services.converter_service import ConverterService
from realtime.services.realtime_surface_service import RealtimeSurfaceService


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


def _python_tool(org, name: str, use_storage: bool) -> PythonCodeTool:
    code = PythonCode.objects.create(code="def main(**kw): return kw")
    return PythonCodeTool.objects.create(
        org=org, name=name, description="test", python_code=code, use_storage=use_storage
    )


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
        ([{"path": "c.txt", "can_view": "deny"}], None),
        # Another org's file never reaches the tool, even when the surface names it.
        (
            [{"path": "own/own.txt", "can_view": "allow"}, {"path": "foreign/foreign.txt", "can_view": "allow", "foreign": True}],
            ["own/own.txt"],
        ),
    ],
    ids=["allow-flag", "only-unset-flags", "deny-only", "foreign-org-file"],
)
def test_storage_tool_gets_only_the_files_the_surface_allows(agent_definition, surface, org, grants, expected_paths):
    foreign_org = Organization.objects.create(name="realtime-surface-storage-foreign-org")
    for grant in grants:
        flags = {name: grant[name] for name in ("can_list", "can_view", "can_edit", "can_delete") if name in grant}
        storage_file = StorageFile.objects.create(
            org=foreign_org if grant.get("foreign") else org, name=grant["path"].rsplit("/", 1)[-1], path=grant["path"]
        )
        SurfaceStorageItem.objects.create(surface=surface, storage_file=storage_file, **flags)
    tool = _python_tool(org, "realtime-surface-storage-py-tool", use_storage=True)

    (resolved,) = _resolve(agent_definition, surface, tool).tools
    python_code = resolved.data.python_code
    if expected_paths is None:
        # Nothing usable granted: the tool is still resolved (the chat starts), with no paths.
        assert (python_code.use_storage, python_code.storage_allowed_paths, python_code.storage_org_prefix) == (
            True, [], f"org_{org.pk}",
        )
        return
    assert python_code.storage_allowed_paths == expected_paths
    # The prefix and org always come from the agent's own org.
    assert (python_code.storage_org_prefix, python_code.org_id) == (f"org_{org.pk}", org.pk)


@pytest.mark.django_db
def test_tool_without_storage_gets_no_storage_scope_whatever_the_surface_grants(agent_definition, surface, org):
    storage_file = StorageFile.objects.create(org=org, name="report.txt", path="reports/report.txt")
    SurfaceStorageItem.objects.create(surface=surface, storage_file=storage_file, can_view="allow")

    (resolved,) = _resolve(agent_definition, surface, _python_tool(org, "realtime-surface-plain-py-tool", use_storage=False)).tools

    python_code = resolved.data.python_code
    assert (python_code.storage_allowed_paths, python_code.storage_org_prefix) == (None, None)
    # org_id is not gated on storage: it is always the agent-definition's own org.
    assert python_code.org_id == agent_definition.org_id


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

    resolution = _resolve(agent_definition, surface, _python_tool("realtime-surfaces-py-tool", use_storage=True))

    expected_paths = sorted([f"{SurfacePlace.ALL}.txt", f"{SurfacePlace.REALTIME}.txt", "owned.txt"])
    assert [entry.path for entry in resolution.storage_access.entries] == expected_paths
    (resolved,) = resolution.tools
    assert resolved.data.python_code.storage_allowed_paths == expected_paths
    assert resolved.data.python_code.storage_access_key == resolution.storage_access.key
