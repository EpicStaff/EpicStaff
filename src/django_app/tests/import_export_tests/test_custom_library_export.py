"""Custom libraries leave with the venvs that install them.

A custom library is a package the organization stored itself, so an export carries
it: an entry naming the versions, and each version's wheel as an archive member.
Only built versions travel, and only those some exported venv's specification can
resolve to. The sandbox is the external boundary and the only thing replaced.
"""

import os
import zipfile

import pytest
from rbac.models.enums import Permission, ResourceType
from rest_framework.exceptions import PermissionDenied, ValidationError

from tables.import_export.enums import EntityType
from tables.import_export.export_format_strategies import ArchiveExportFormatStrategy
from tables.import_export.permissions import ExportAccessPolicy
from tables.import_export.registry import entity_registry
from tables.import_export.services.export_service import ExportService
from tables.models import PythonCode, PythonCodeTool
from tests.helpers import UNRESTRICTED_EXPORT_POLICY
from tests.import_export_tests.venv_fakes import upstream_library, upstream_venv, upstream_wheel


class PermissionsWithout:
    """Grants everything except the named resources."""

    def __init__(self, *denied: ResourceType):
        self._denied = set(denied)

    def can(self, resource: ResourceType, permission: Permission) -> bool:
        return resource not in self._denied


def tool_on(org, venv_binding, *, name="Fetch orders"):
    python_code = PythonCode.objects.create(
        code="def main(): return 1", entrypoint="main", venv=venv_binding
    )
    return PythonCodeTool.objects.create(org=org, name=name, description="d", python_code=python_code)


def custom_venv(sandbox, org, *, specification=">=1.0", venv_id, name="scraper-venv"):
    return upstream_venv(
        sandbox,
        org,
        name=name,
        libs=[{"name": "acme-core", "specification": specification, "is_custom": True}],
        venv_id=venv_id,
    )


def export_tools(org, *tools):
    return ExportService(entity_registry).export_entities(
        EntityType.PYTHON_CODE_TOOL,
        [tool.id for tool in tools],
        org_id=org.id,
        policy=UNRESTRICTED_EXPORT_POLICY,
    )


def versions_of(entry):
    return [version["version"] for version in entry["versions"]]


@pytest.mark.django_db
class TestCustomLibraryExport:
    def test_export_carries_library_entry_and_wheel_members(
        self, default_org, sandbox, library_sandbox
    ):
        library = upstream_library(library_sandbox, default_org, library_id=77)
        for wheel_id, version in ((501, "0.9"), (502, "1.0"), (503, "1.1")):
            upstream_wheel(library_sandbox, 77, version, wheel_id=wheel_id)
        tool = tool_on(default_org, custom_venv(sandbox, default_org, venv_id=4711))

        result = export_tools(default_org, tool)

        assert result.data["version"] == 8
        assert result.data[EntityType.CUSTOM_LIBRARY] == [
            {
                "id": library.pk,
                "name": "acme-core",
                "versions": [
                    {
                        "version": "1.0",
                        "file": f"custom_libraries/{library.pk}/acme_core-1.0-py3-none-any.whl",
                    },
                    {
                        "version": "1.1",
                        "file": f"custom_libraries/{library.pk}/acme_core-1.1-py3-none-any.whl",
                    },
                ],
            }
        ]
        path = ArchiveExportFormatStrategy().render_to_file(result)
        try:
            with zipfile.ZipFile(path) as archive:
                for version in result.data[EntityType.CUSTOM_LIBRARY][0]["versions"]:
                    assert archive.read(version["file"]) == f"wheel 77 {version['version']}".encode()
        finally:
            os.unlink(path)

    def test_two_venvs_share_one_entry_with_union_of_versions(
        self, default_org, sandbox, library_sandbox
    ):
        upstream_library(library_sandbox, default_org, library_id=77)
        for wheel_id, version in ((501, "0.9"), (502, "1.0"), (503, "1.1")):
            upstream_wheel(library_sandbox, 77, version, wheel_id=wheel_id)
        first = tool_on(
            default_org,
            custom_venv(sandbox, default_org, specification="==1.0", venv_id=4711, name="first"),
            name="First",
        )
        second = tool_on(
            default_org,
            custom_venv(sandbox, default_org, specification="==1.1", venv_id=4712, name="second"),
            name="Second",
        )

        result = export_tools(default_org, first, second)

        [entry] = result.data[EntityType.CUSTOM_LIBRARY]
        assert versions_of(entry) == ["1.0", "1.1"]

    def test_a_failed_or_building_version_is_never_exported(
        self, default_org, sandbox, library_sandbox
    ):
        upstream_library(library_sandbox, default_org, library_id=77)
        upstream_wheel(library_sandbox, 77, "1.0", wheel_id=501)
        upstream_wheel(library_sandbox, 77, "1.1", status="failed", wheel_id=502)
        upstream_wheel(library_sandbox, 77, "1.2", status="processing", wheel_id=503)
        tool = tool_on(default_org, custom_venv(sandbox, default_org, venv_id=4711))

        [entry] = export_tools(default_org, tool).data[EntityType.CUSTOM_LIBRARY]

        assert versions_of(entry) == ["1.0"]

    def test_unbuilt_spec_fails_the_export(self, default_org, sandbox, library_sandbox):
        upstream_library(library_sandbox, default_org, library_id=77)
        upstream_wheel(library_sandbox, 77, "1.0", status="processing", wheel_id=501)
        tool = tool_on(default_org, custom_venv(sandbox, default_org, venv_id=4711))

        with pytest.raises(ValidationError) as refusal:
            export_tools(default_org, tool)

        assert refusal.value.detail["code"] == "custom_library_unbuilt"
        assert "acme-core" in str(refusal.value.detail["detail"])
        assert ">=1.0" in str(refusal.value.detail["detail"])

    def test_a_version_removed_mid_export_fails_the_archive(
        self, default_org, sandbox, library_sandbox
    ):
        upstream_library(library_sandbox, default_org, library_id=77)
        upstream_wheel(library_sandbox, 77, "1.0", wheel_id=501)
        tool = tool_on(default_org, custom_venv(sandbox, default_org, venv_id=4711))
        result = export_tools(default_org, tool)
        library_sandbox.wheels[77].clear()

        with pytest.raises(ValidationError) as refusal:
            ArchiveExportFormatStrategy().render_to_file(result)

        assert refusal.value.detail["code"] == "custom_library_changed"

    def test_a_version_whose_file_is_gone_fails_the_export_naming_it(
        self, default_org, sandbox, library_sandbox
    ):
        """The sandbox still lists the version as built, but its object store lost the
        file: the export says which version of which library, not an unexpected error."""
        upstream_library(library_sandbox, default_org, library_id=77)
        upstream_wheel(library_sandbox, 77, "1.0", wheel_id=501)
        tool = tool_on(default_org, custom_venv(sandbox, default_org, venv_id=4711))
        result = export_tools(default_org, tool)
        library_sandbox.missing_files.add(501)

        with pytest.raises(ValidationError) as refusal:
            ArchiveExportFormatStrategy().render_to_file(result)

        assert refusal.value.detail["code"] == "custom_library_file_missing"
        assert str(refusal.value.detail["detail"]) == (
            "Version 1.0 of the custom library 'acme-core' has no file in storage, so it "
            "cannot be exported."
        )

    def test_a_library_of_another_organization_stays_out(
        self, default_org, sandbox, library_sandbox
    ):
        """Library names are unique per organization only, so a same-named library of
        another tenant must never be the one exported."""
        from rbac.models import Organization

        other_org = Organization.objects.create(name="Other library owner")
        upstream_library(library_sandbox, other_org, library_id=88)
        upstream_wheel(library_sandbox, 88, "1.0", wheel_id=601)
        tool = tool_on(default_org, custom_venv(sandbox, default_org, venv_id=4711))

        with pytest.raises(ValidationError) as refusal:
            export_tools(default_org, tool)

        assert refusal.value.detail["code"] == "custom_library_missing"
        assert "acme-core" in str(refusal.value.detail["detail"])

    def test_export_without_read_on_custom_libraries_is_refused(
        self, default_org, sandbox, library_sandbox
    ):
        """The wheels are the organization's private package code: an exporter who may
        not read custom libraries must not get them in the archive."""
        upstream_library(library_sandbox, default_org, library_id=77)
        upstream_wheel(library_sandbox, 77, "1.0", wheel_id=501)
        tool = tool_on(default_org, custom_venv(sandbox, default_org, venv_id=4711))

        with pytest.raises(PermissionDenied) as refusal:
            ExportService(entity_registry).export_entities(
                EntityType.PYTHON_CODE_TOOL,
                [tool.id],
                org_id=default_org.id,
                policy=ExportAccessPolicy(PermissionsWithout(ResourceType.CUSTOM_LIBRARIES)),
            )

        assert "acme-core" in str(refusal.value.detail)
