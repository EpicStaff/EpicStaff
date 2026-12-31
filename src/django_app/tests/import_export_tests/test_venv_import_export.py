"""Virtual environments crossing an export/import boundary.

The environment itself lives in the sandbox service and only its binding lives
here, so this is the one entity whose import writes outside the transaction. The
sandbox is the external boundary and the only thing replaced: the `sandbox` fixture
stands in for it and records what it was asked to create and remove.

Two numbers are deliberately kept apart throughout: a binding's pk, which is what
the file and the rest of django use, and the id the sandbox knows the environment
under. Confusing them would run code in the wrong environment, so no test lets
them coincide.
"""

import json
from unittest.mock import patch

import pytest
from django.urls import reverse
from proxies.sandbox.models import SandboxVenvBinding
from rbac.models import Organization
from rest_framework.exceptions import PermissionDenied

from rbac.models.enums import Permission, ResourceType

from import_export.enums import EntityType
from import_export.id_mapper import IDMapper
from import_export.registry import entity_registry
from import_export.schemas import ImportSettings
from import_export.services.export_service import ExportService
from import_export.services.import_service import ImportService
from proxies.import_export.strategies.venv import VenvStrategy
from tables.models import Graph, PythonCode, PythonNode
from tests.helpers import UNRESTRICTED_EXPORT_POLICY, data_to_json_file
from tests.import_export_tests.venv_fakes import upstream_library, upstream_venv, upstream_wheel
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tools.models import PythonCodeTool


@pytest.fixture
def target_org(db):
    return Organization.objects.create(name="Org venv import target")


def tool_in(org, binding, *, name="Fetch orders", code="def main(): return 1"):
    python_code = PythonCode.objects.create(code=code, entrypoint="main", venv=binding)
    return PythonCodeTool.objects.create(
        org=org, name=name, description="d", python_code=python_code
    )


def export_tool(tool, org):
    export_result = ExportService(entity_registry).export_entities(
        EntityType.PYTHON_CODE_TOOL,
        [tool.id],
        org_id=org.id,
        policy=UNRESTRICTED_EXPORT_POLICY,
    )
    return export_result.data


def import_into(export_data, org, user=None, effective_permissions=None):
    return ImportService(entity_registry).import_data(
        export_data,
        main_entity=EntityType.PYTHON_CODE_TOOL,
        settings=ImportSettings(),
        org_id=org.id,
        user=user,
        effective_permissions=effective_permissions,
    )


class PermissionsWithout:
    """Grants everything except the named resources."""

    def __init__(self, *denied: ResourceType):
        self._denied = set(denied)

    def can(self, resource: ResourceType, permission: Permission) -> bool:
        return resource not in self._denied


@pytest.mark.django_db
class TestExport:
    def test_the_environment_the_code_runs_in_travels_with_it(self, default_org, sandbox):
        binding = upstream_venv(sandbox, default_org, venv_id=4711)

        export_data = export_tool(tool_in(default_org, binding), default_org)

        [venv] = export_data[EntityType.VENV]
        assert venv["name"] == "scraper-venv"
        assert venv["libs"] == [{"name": "httpx", "specification": ">=0.28"}]
        # Addressed by the binding, so the importing system can remap it like any id.
        assert venv["id"] == binding.pk

    @pytest.mark.parametrize(
        ("library", "exported"),
        [
            # `version` carries the author's pin and the build's result in one field, so
            # it is not exported; a pin with no specification of its own becomes one.
            pytest.param(
                {"name": "httpx", "specification": "", "version": "0.28.1"},
                {"name": "httpx", "specification": "==0.28.1"},
                id="pin-becomes-specifier",
            ),
            pytest.param(
                {"name": "httpx", "specification": ">=0.28", "version": "0.28.1"},
                {"name": "httpx", "specification": ">=0.28"},
                id="resolved-version-dropped",
            ),
        ],
    )
    def test_a_library_is_exported_as_its_specifier(self, default_org, sandbox, library, exported):
        binding = upstream_venv(sandbox, default_org, libs=[library], venv_id=4711)

        export_data = export_tool(tool_in(default_org, binding), default_org)

        assert export_data[EntityType.VENV][0]["libs"] == [exported]

    def test_a_stored_library_is_exported_marked_custom(
        self, default_org, sandbox, library_sandbox
    ):
        """Without the marking the importing side would resolve the name against a
        package index, which may answer with someone else's package."""
        upstream_library(library_sandbox, default_org, library_id=77)
        upstream_wheel(library_sandbox, 77, "1.0", wheel_id=501)
        binding = upstream_venv(
            sandbox,
            default_org,
            libs=[
                {"name": "acme-core", "specification": ">=1.0", "is_custom": True},
                {"name": "httpx", "specification": ">=0.28"},
            ],
            venv_id=4711,
        )

        export_data = export_tool(tool_in(default_org, binding), default_org)

        assert export_data[EntityType.VENV][0]["libs"] == [
            {"name": "acme-core", "specification": ">=1.0", "is_custom": True},
            {"name": "httpx", "specification": ">=0.28"},
        ]

    def test_a_built_in_tools_environment_of_another_org_stays_out(
        self, default_org, target_org, sandbox
    ):
        """A built-in tool is one row shared by every org, so the environment on it
        can be another tenant's. Its name and libraries must not reach this file."""
        foreign = upstream_venv(sandbox, target_org, name="their-venv", venv_id=4712)
        built_in = tool_in(default_org, foreign, name="Shared")
        PythonCodeTool.objects.filter(pk=built_in.pk).update(built_in=True)

        export_data = export_tool(built_in, default_org)

        assert export_data.get(EntityType.VENV, []) == []


@pytest.mark.django_db
class TestImport:
    def test_the_environment_is_created_and_bound_to_the_importing_org(
        self, default_org, target_org, sandbox, regular_user
    ):
        binding = upstream_venv(sandbox, default_org, venv_id=4711)
        export_data = export_tool(tool_in(default_org, binding), default_org)

        id_mapper, _ = import_into(export_data, target_org, user=regular_user)

        [new_binding_id] = id_mapper.get_created_ids(EntityType.VENV)
        new_binding = SandboxVenvBinding.objects.get(pk=new_binding_id)
        assert new_binding.org_id == target_org.id
        assert new_binding.created_by_id == regular_user.id
        # A fresh environment upstream, under an id of the sandbox's choosing,
        # in the importing org's scope.
        upstream = sandbox.venvs[int(new_binding.resource_id)]
        assert upstream["name"] == "scraper-venv"
        assert upstream["scope"] == str(target_org.id)
        assert new_binding.resource_id != str(binding.pk)
        imported = PythonCodeTool.objects.get(org=target_org)
        assert imported.python_code.venv_id == new_binding_id

    def test_the_default_mark_stays_with_the_organization_that_set_it(
        self, default_org, target_org, sandbox, regular_user
    ):
        """The default is a setting of an organization, not part of the environment."""
        source = upstream_venv(sandbox, default_org, venv_id=4711)
        SandboxVenvBinding.objects.filter(pk=source.pk).update(is_default=True)
        target_default = upstream_venv(sandbox, target_org, name="their-default", venv_id=4712)
        SandboxVenvBinding.objects.filter(pk=target_default.pk).update(is_default=True)

        export_data = export_tool(tool_in(default_org, source), default_org)
        id_mapper, _ = import_into(export_data, target_org, user=regular_user)

        assert "is_default" not in export_data[EntityType.VENV][0]
        [new_binding_id] = id_mapper.get_created_ids(EntityType.VENV)
        assert SandboxVenvBinding.objects.get(pk=new_binding_id).is_default is False
        target_default.refresh_from_db()
        assert target_default.is_default is True

    def test_an_identical_environment_of_the_org_is_reused_without_create_permission(
        self, default_org, target_org, sandbox, regular_user
    ):
        source = upstream_venv(sandbox, default_org, venv_id=4711)
        export_data = export_tool(tool_in(default_org, source), default_org)
        own = upstream_venv(sandbox, target_org, venv_id=4712)

        id_mapper, _ = import_into(
            export_data,
            target_org,
            user=regular_user,
            effective_permissions=PermissionsWithout(ResourceType.VENVS),
        )

        assert id_mapper.get_created_ids(EntityType.VENV) == []
        assert list(SandboxVenvBinding.objects.filter(org_id=target_org.id)) == [own]
        imported = PythonCodeTool.objects.get(org=target_org)
        assert imported.python_code.venv_id == own.pk
        assert sandbox.create_requests == []

    @pytest.mark.parametrize(
        ("name", "libs", "status"),
        [
            pytest.param("other-name", None, "completed", id="another-name"),
            pytest.param(
                None, [{"name": "httpx", "specification": ">=0.29"}], "completed", id="another-spec"
            ),
            pytest.param(None, [], "completed", id="no-libraries"),
            # Handing the flow a known-broken environment is worse than building one.
            pytest.param(None, None, "failed", id="build-failed"),
            # A package this installation stores is not the one a package index
            # answers to that name, so an environment built on it is another
            # environment.
            pytest.param(
                None,
                [{"name": "httpx", "specification": ">=0.28", "is_custom": True}],
                "completed",
                id="a-stored-package-of-the-same-name",
            ),
        ],
    )
    def test_an_environment_that_differs_is_not_reused(
        self, default_org, target_org, sandbox, regular_user, name, libs, status
    ):
        source = upstream_venv(sandbox, default_org, venv_id=4711)
        export_data = export_tool(tool_in(default_org, source), default_org)
        upstream_venv(
            sandbox,
            target_org,
            name=name or "scraper-venv",
            libs=libs,
            status=status,
            venv_id=4712,
        )

        id_mapper, _ = import_into(export_data, target_org, user=regular_user)

        assert len(id_mapper.get_created_ids(EntityType.VENV)) == 1

    def test_an_environment_named_like_one_of_the_org_is_renamed(
        self, default_org, target_org, sandbox, regular_user
    ):
        """Not reused, since its libraries differ, and a venv name is unique in an org."""
        source = upstream_venv(sandbox, default_org, venv_id=4711)
        export_data = export_tool(tool_in(default_org, source), default_org)
        upstream_venv(sandbox, target_org, libs=[], venv_id=4712)

        id_mapper, _ = import_into(export_data, target_org, user=regular_user)

        [new_binding_id] = id_mapper.get_created_ids(EntityType.VENV)
        new_binding = SandboxVenvBinding.objects.get(pk=new_binding_id)
        assert sandbox.venvs[int(new_binding.resource_id)]["name"] == "scraper-venv-2"


class TestCreatePermission:
    """A missing CREATE on venvs is refused before the sandbox starts a build.

    Removing the environment when the import rolls back is too late: by then its
    libraries may already be installing.
    """

    @pytest.mark.django_db
    def test_a_flow_import_is_refused_before_the_sandbox_is_asked_to_create(
        self, acme, beta, sandbox, client_as, custom_role_user
    ):
        graph = Graph.objects.create(name="Scraper", metadata={"nodes": [], "edges": []}, org=beta)
        PythonNode.objects.create(
            graph=graph,
            node_name="scrape",
            python_code=PythonCode.objects.create(
                code="def main(): return 1",
                entrypoint="main",
                venv=upstream_venv(sandbox, beta, venv_id=4711),
            ),
        )
        export_data = (
            ExportService(entity_registry)
            .export_entities(
                EntityType.GRAPH, [graph.id], org_id=beta.id, policy=UNRESTRICTED_EXPORT_POLICY
            )
            .data
        )
        importer = custom_role_user(
            acme,
            "flows-only-venv-importer@example.com",
            {ResourceType.FLOWS: Permission.CREATE | Permission.READ},
        )
        client = client_as(importer)
        client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

        response = client.post(
            reverse("graphs-import-entity"),
            {"file": data_to_json_file(data=export_data, filename="flow.json")},
            format="multipart",
        )

        assert response.status_code == 403, response.content
        assert "venvs" in json.dumps(response.json())
        assert sandbox.create_requests == []
        assert not SandboxVenvBinding.objects.filter(org_id=acme.id).exists()
        assert not Graph.objects.filter(org=acme).exists()

    def test_the_strategy_refuses_before_the_sandbox_is_asked_to_create(self):
        """Needs no database: without an org there is nothing to look up for reuse.

        The service is replaced rather than the sandbox client, because it opens a
        transaction before it calls the client.
        """
        create_requests = []

        def create(service, data, **kwargs):
            create_requests.append(data)
            return SandboxVenvBinding(pk=1, resource_id="9001"), {"id": 9001, **data}

        with (
            patch("proxies.sandbox.services.VenvService.create", create),
            pytest.raises(PermissionDenied) as refusal,
        ):
            VenvStrategy().import_entity(
                {"id": 7, "name": "scraper-venv", "libs": [{"name": "httpx"}]},
                IDMapper(),
                effective_permissions=PermissionsWithout(ResourceType.VENVS),
            )

        assert "venvs" in str(refusal.value.detail)
        assert create_requests == []


@pytest.mark.django_db
class TestFileCannotReachAnotherOrgsEnvironment:
    def test_code_naming_an_environment_the_file_does_not_carry_is_refused(
        self, default_org, target_org, sandbox, regular_user
    ):
        """`venv` in the file is the exporting system's binding pk and is remapped.

        A hand-edited file could otherwise name a binding of any org: the column is
        a real foreign key, so the database would take it and the code would run in
        another tenant's environment.
        """
        foreign = upstream_venv(sandbox, target_org, name="their-venv", venv_id=4712)
        source = upstream_venv(sandbox, default_org, venv_id=4711)
        export_data = export_tool(tool_in(default_org, source), default_org)
        export_data.pop(EntityType.VENV)
        export_data[EntityType.PYTHON_CODE_TOOL][0]["python_code"]["venv"] = foreign.pk

        with pytest.raises(ValueError):
            import_into(export_data, target_org, user=regular_user)

        assert not PythonCodeTool.objects.filter(org=target_org).exists()


@pytest.mark.django_db
class TestRollback:
    def test_a_failed_import_removes_the_environment_it_created(
        self, default_org, target_org, sandbox, regular_user
    ):
        """The rollback takes the binding with it. Left alone, the sandbox would keep
        an environment no org can see, use, or delete through the API."""
        source = upstream_venv(sandbox, default_org, venv_id=4711)
        export_data = export_tool(tool_in(default_org, source), default_org)

        # Denied on the tool, not on the venv: the refusal has to land after the
        # environment was already created upstream, or there is nothing to undo.
        with pytest.raises(PermissionDenied):
            import_into(
                export_data,
                target_org,
                user=regular_user,
                effective_permissions=PermissionsWithout(ResourceType.TOOLS),
            )

        [created_id] = sandbox.removed
        assert sandbox.venvs[int(created_id)]["name"] == "scraper-venv"
        assert not SandboxVenvBinding.objects.filter(org_id=target_org.id).exists()

    def test_a_reused_environment_is_never_removed(
        self, default_org, target_org, sandbox, regular_user
    ):
        source = upstream_venv(sandbox, default_org, venv_id=4711)
        export_data = export_tool(tool_in(default_org, source), default_org)
        upstream_venv(sandbox, target_org, venv_id=4712)

        with pytest.raises(PermissionDenied):
            import_into(
                export_data,
                target_org,
                user=regular_user,
                effective_permissions=PermissionsWithout(ResourceType.TOOLS),
            )

        assert sandbox.removed == []
        assert SandboxVenvBinding.objects.filter(resource_id="4712").exists()


@pytest.mark.django_db
class TestToolReuseFollowsTheEnvironment:
    """A tool is matched on the environment its code runs in.

    That is what makes re-importing a flow leave both alone: reuse the environment
    and the tool running in it matches too. `find_existing` is called directly
    because the main entity of an import is always created, never matched.
    """

    def entry_from(self, tool, org):
        export_data = export_tool(tool, org)
        return export_data[EntityType.PYTHON_CODE_TOOL][0]

    def test_a_tool_on_the_same_environment_is_matched(self, default_org, sandbox):
        binding = upstream_venv(sandbox, default_org, venv_id=4711)
        tool = tool_in(default_org, binding)
        entry = self.entry_from(tool, default_org)

        id_mapper = IDMapper()
        id_mapper.map(EntityType.VENV, entry["python_code"]["venv"], binding.pk)
        found = entity_registry.get_strategy(EntityType.PYTHON_CODE_TOOL).find_existing(
            entry, id_mapper, org_id=default_org.id
        )

        assert found == tool

    def test_the_same_code_in_another_environment_is_not_matched(self, default_org, sandbox):
        binding = upstream_venv(sandbox, default_org, venv_id=4711)
        other = upstream_venv(sandbox, default_org, name="other-venv", venv_id=4712)
        entry = self.entry_from(tool_in(default_org, binding), default_org)

        id_mapper = IDMapper()
        id_mapper.map(EntityType.VENV, entry["python_code"]["venv"], other.pk)
        found = entity_registry.get_strategy(EntityType.PYTHON_CODE_TOOL).find_existing(
            entry, id_mapper, org_id=default_org.id
        )

        assert found is None
