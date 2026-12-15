"""Custom libraries arriving with the venvs that install them.

A library name is unique in an organization and cannot be changed, so an import has
three outcomes: create the library where the name is free, reuse it where every
carried version is already there byte for byte, and refuse anything else. The
sandbox is the external boundary and the only thing replaced.
"""

import copy
import os
from unittest.mock import patch

import pytest
from django.db import IntegrityError
from foundation.transport.http.errors import ClientValidationError
from proxies.sandbox.models import SandboxCustomLibraryBinding, SandboxVenvBinding
from rbac.models import Organization
from rbac.models.enums import ResourceType
from rest_framework.exceptions import PermissionDenied, ValidationError

from tables.import_export.archive import ImportArchive
from tables.import_export.enums import EntityType
from tables.import_export.export_format_strategies import ArchiveExportFormatStrategy
from tables.import_export.registry import entity_registry
from tables.import_export.schemas import ImportSettings
from tables.import_export.services.import_service import ImportService
from tables.import_export.services.partial_export_service import (
    GraphPartialExportService,
    NodeRef,
)
from tables.import_export.services.partial_import_service import PartialImportService
from tables.models import Graph, PythonCode, PythonNode
from tests.helpers import UNRESTRICTED_EXPORT_POLICY
from tests.import_export_tests.test_custom_library_export import (
    PermissionsWithout,
    custom_venv,
    export_tools,
    tool_on,
)
from tests.import_export_tests.venv_fakes import upstream_library, upstream_wheel


@pytest.fixture
def target_org(db):
    return Organization.objects.create(name="Org custom library import target")


@pytest.fixture
def exported(default_org, sandbox, library_sandbox):
    """A tool whose venv installs `acme-core` (versions 1.0 and 1.1), exported."""
    upstream_library(library_sandbox, default_org, library_id=77)
    upstream_wheel(library_sandbox, 77, "1.0", wheel_id=501)
    upstream_wheel(library_sandbox, 77, "1.1", wheel_id=502)
    tool = tool_on(default_org, custom_venv(sandbox, default_org, venv_id=4711))
    return export_tools(default_org, tool)


def import_archive(result, org, *, user=None, effective_permissions=None, edit=None):
    """Write `result` as an archive and import it into `org`, as an import job does."""
    path = ArchiveExportFormatStrategy().render_to_file(result)
    try:
        with ImportArchive.open(path) as archive:
            data = archive.envelope()
            if edit is not None:
                edit(data)
            id_mapper, _ = ImportService(entity_registry).import_data(
                data,
                main_entity=EntityType.PYTHON_CODE_TOOL,
                settings=ImportSettings(),
                org_id=org.id,
                user=user,
                effective_permissions=effective_permissions,
                archive=archive,
            )
            return id_mapper
    finally:
        os.unlink(path)


def target_library(library_sandbox, org, versions, *, library_id=90):
    """`acme-core` in `org` with `versions`: version -> wheel bytes."""
    upstream_library(library_sandbox, org, library_id=library_id)
    for offset, (version, content) in enumerate(versions.items()):
        wheel = upstream_wheel(library_sandbox, library_id, version, wheel_id=700 + offset)
        wheel["content"] = content


@pytest.mark.django_db
class TestCustomLibraryImport:
    def test_import_creates_library_with_carried_versions(
        self, exported, target_org, sandbox, library_sandbox, regular_user
    ):
        id_mapper = import_archive(exported, target_org, user=regular_user)

        [binding_id] = id_mapper.get_created_ids(EntityType.CUSTOM_LIBRARY)
        binding = SandboxCustomLibraryBinding.objects.get(pk=binding_id, org_id=target_org.id)
        library_id = int(binding.resource_id)
        assert library_sandbox.uploads == [
            (library_id, "acme_core-1.0-py3-none-any.whl"),
            (library_id, "acme_core-1.1-py3-none-any.whl"),
        ]
        assert [wheel["content"] for wheel in library_sandbox.wheels[library_id]] == [
            b"wheel 77 1.0",
            b"wheel 77 1.1",
        ]
        [venv_binding] = SandboxVenvBinding.objects.filter(org_id=target_org.id)
        assert sandbox.venvs[int(venv_binding.resource_id)]["libs"] == [
            {"name": "acme-core", "specification": ">=1.0", "is_custom": True}
        ]

    def test_created_library_is_authored_by_the_importing_user(
        self, exported, target_org, library_sandbox, regular_user
    ):
        id_mapper = import_archive(exported, target_org, user=regular_user)

        [binding_id] = id_mapper.get_created_ids(EntityType.CUSTOM_LIBRARY)
        assert SandboxCustomLibraryBinding.objects.get(pk=binding_id).created_by_id == regular_user.id

    def test_reimport_reuses_identical_library(
        self, exported, default_org, library_sandbox, regular_user
    ):
        id_mapper = import_archive(exported, default_org, user=regular_user)

        assert id_mapper.get_created_ids(EntityType.CUSTOM_LIBRARY) == []
        assert library_sandbox.uploads == []

    def test_reuse_matches_canonical_name(
        self, exported, default_org, library_sandbox, regular_user
    ):
        def rename(data):
            data[EntityType.CUSTOM_LIBRARY][0]["name"] = "Acme_Core"

        id_mapper = import_archive(exported, default_org, user=regular_user, edit=rename)

        assert id_mapper.get_created_ids(EntityType.CUSTOM_LIBRARY) == []
        assert library_sandbox.uploads == []

    def test_same_version_other_bytes_is_a_conflict(
        self, exported, target_org, library_sandbox, regular_user
    ):
        target_library(library_sandbox, target_org, {"1.0": b"wheel 77 1.0", "1.1": b"rebuilt"})

        with pytest.raises(ValidationError) as refusal:
            import_archive(exported, target_org, user=regular_user)

        assert refusal.value.detail["code"] == "custom_library_conflict"
        message = str(refusal.value.detail["detail"])
        assert "acme-core" in message
        assert "1.1" in message
        assert "1.0" not in message
        assert library_sandbox.uploads == []
        assert not SandboxVenvBinding.objects.filter(org_id=target_org.id).exists()

    def test_missing_version_is_a_conflict(
        self, exported, target_org, library_sandbox, regular_user
    ):
        target_library(library_sandbox, target_org, {"1.0": b"wheel 77 1.0"})

        with pytest.raises(ValidationError) as refusal:
            import_archive(exported, target_org, user=regular_user)

        assert refusal.value.detail["code"] == "custom_library_conflict"
        assert "1.1" in str(refusal.value.detail["detail"])
        assert library_sandbox.uploads == []

    def test_no_create_permission_is_refused(
        self, exported, target_org, library_sandbox, regular_user
    ):
        with pytest.raises(PermissionDenied) as refusal:
            import_archive(
                exported,
                target_org,
                user=regular_user,
                effective_permissions=PermissionsWithout(ResourceType.CUSTOM_LIBRARIES),
            )

        assert "custom_libraries" in str(refusal.value.detail)
        assert not SandboxCustomLibraryBinding.objects.filter(org_id=target_org.id).exists()
        # Refused before the wheels go anywhere, not created and then rolled back.
        assert library_sandbox.uploads == []

    def test_reuse_needs_no_create_permission(
        self, exported, default_org, library_sandbox, regular_user
    ):
        id_mapper = import_archive(
            exported,
            default_org,
            user=regular_user,
            effective_permissions=PermissionsWithout(ResourceType.CUSTOM_LIBRARIES),
        )

        assert id_mapper.get_created_ids(EntityType.CUSTOM_LIBRARY) == []

    def test_plain_json_with_libraries_needs_an_archive(
        self, exported, target_org, library_sandbox, regular_user
    ):
        with pytest.raises(ValidationError) as refusal:
            ImportService(entity_registry).import_data(
                copy.deepcopy(exported.data),
                main_entity=EntityType.PYTHON_CODE_TOOL,
                settings=ImportSettings(),
                org_id=target_org.id,
                user=regular_user,
            )

        assert refusal.value.detail["code"] == "archive_required"

    @pytest.mark.parametrize(
        "member",
        ["../acme_core-1.0-py3-none-any.whl", "custom_libraries/1/acme_core-1.0.tar.gz", "other/a.whl"],
    )
    def test_member_outside_custom_libraries_is_refused(
        self, exported, target_org, library_sandbox, regular_user, member
    ):
        def point_elsewhere(data):
            data[EntityType.CUSTOM_LIBRARY][0]["versions"][0]["file"] = member

        with pytest.raises(ValidationError) as refusal:
            import_archive(exported, target_org, user=regular_user, edit=point_elsewhere)

        assert refusal.value.detail["code"] == "invalid_archive"
        assert library_sandbox.uploads == []

    def test_failed_import_removes_created_library_after_venvs(
        self, default_org, target_org, sandbox, library_sandbox, regular_user
    ):
        """The sandbox refuses to delete a library a venv still installs."""
        upstream_library(library_sandbox, default_org, library_id=77)
        upstream_wheel(library_sandbox, 77, "1.0", wheel_id=501)
        first = tool_on(
            default_org, custom_venv(sandbox, default_org, venv_id=4711, name="first"), name="First"
        )
        second = tool_on(
            default_org, custom_venv(sandbox, default_org, venv_id=4712, name="second"), name="Second"
        )
        result = export_tools(default_org, first, second)
        sandbox.refusals["second"] = "This venv cannot be built."
        # One removal log for both, so the order across venvs and libraries shows.
        library_sandbox.removed = sandbox.removed

        with pytest.raises(ClientValidationError) as refusal:
            import_archive(result, target_org, user=regular_user)

        assert "This venv cannot be built." in str(refusal.value)

        assert len(sandbox.removed) == 2
        assert not sandbox.removed[0].startswith("library:")
        assert sandbox.removed[1].startswith("library:")

    def test_a_library_is_removed_even_when_its_binding_is_not_written(
        self, exported, target_org, library_sandbox, regular_user
    ):
        """The library exists upstream before its binding does; a failed binding insert
        must not leave it behind, holding the name in the organization for good."""
        with patch.object(
            SandboxCustomLibraryBinding.objects, "create", side_effect=IntegrityError("refused")
        ):
            with pytest.raises(IntegrityError):
                import_archive(exported, target_org, user=regular_user)

        [created_library_id] = [
            library_id for library_id, _filename in library_sandbox.uploads
        ]
        assert library_sandbox.removed == [f"library:{created_library_id}"]

    def test_failed_partial_import_removes_created_library_after_venvs(
        self, default_org, target_org, sandbox, library_sandbox, regular_user
    ):
        upstream_library(library_sandbox, default_org, library_id=77)
        upstream_wheel(library_sandbox, 77, "1.0", wheel_id=501)
        source_graph = Graph.objects.create(
            name="Source", metadata={"nodes": [], "edges": []}, org=default_org
        )
        nodes = [
            PythonNode.objects.create(
                graph=source_graph,
                python_code=PythonCode.objects.create(
                    code="# x",
                    venv=custom_venv(sandbox, default_org, venv_id=venv_id, name=name),
                ),
                node_name=name,
            )
            for venv_id, name in ((4711, "first"), (4712, "second"))
        ]
        result = GraphPartialExportService(entity_registry).export(
            [NodeRef(EntityType.PYTHON_NODE, node.id) for node in nodes],
            org_id=default_org.id,
            policy=UNRESTRICTED_EXPORT_POLICY,
        )
        target_graph = Graph.objects.create(
            name="Target", metadata={"nodes": [], "edges": []}, org=target_org
        )
        sandbox.refusals["second"] = "This venv cannot be built."
        # One removal log for both, so the order across venvs and libraries shows.
        library_sandbox.removed = sandbox.removed
        path = ArchiveExportFormatStrategy().render_to_file(result)
        try:
            with ImportArchive.open(path) as archive:
                with pytest.raises(ClientValidationError):
                    PartialImportService(entity_registry).import_data(
                        archive.envelope(),
                        target_graph,
                        org_id=target_org.id,
                        user=regular_user,
                        archive=archive,
                    )
        finally:
            os.unlink(path)

        assert len(sandbox.removed) == 2
        assert not sandbox.removed[0].startswith("library:")
        assert sandbox.removed[1].startswith("library:")
