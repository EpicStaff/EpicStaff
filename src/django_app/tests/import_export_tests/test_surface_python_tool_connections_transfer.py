"""A python tool connection keeps its name, description and settings through a copy
and an export/import, and a secret marker in its settings is a new secret reference
there: copying or importing it needs secrets:USE."""

import json

import pytest
from rest_framework.exceptions import ValidationError

from agents.models import Surface
from agents.services.surface_service import SurfaceService
from tables.services.machine_file_access.copying import _FileAccessCopy
from rbac.models.enums import Permission, ResourceType
from tables.import_export.enums import EntityType
from tables.import_export.id_mapper import IDMapper
from tables.import_export.strategies.surface import SurfaceStrategy
from tables.models.python_models import PythonCode, PythonCodeTool
from tables.services.secrets.exceptions import SecretUseDeniedError
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

MARKER_SETTINGS = {"db_uri": "epicstaff_secret(prod_db)"}


@pytest.fixture
def python_tool(acme):
    return PythonCodeTool.objects.create(
        org=acme,
        name="transfer-tool",
        description="test",
        python_code=PythonCode.objects.create(code="def main(): pass"),
    )


@pytest.fixture
def no_use_user(custom_role_user, acme):
    return custom_role_user(
        acme,
        "transfer-nouse@example.com",
        {ResourceType.SECRETS: Permission.READ, ResourceType.SURFACES: Permission.READ},
    )


def _surface(org, python_tool, settings, name="transfer-surface"):
    surface = Surface.objects.create(org=org, name=name)
    surface.python_tools.create(
        python_tool=python_tool,
        mode="allow",
        name="production_db",
        description="Read production.",
        settings=settings,
    )
    return surface


def _connection_fields(surface):
    return list(surface.python_tools.values_list("name", "description", "settings"))


@pytest.mark.django_db
class TestCopy:
    def test_clone_keeps_the_connection_fields(self, acme, python_tool, admin_acme):
        source = _surface(acme, python_tool, MARKER_SETTINGS)

        clone = SurfaceService.clone_surface(
            source,
                name="transfer-clone",
                owner_agent=None,
                user=admin_acme,
                file_access=_FileAccessCopy.for_user(admin_acme, acme.pk),
        )

        assert _connection_fields(clone) == [
            ("production_db", "Read production.", MARKER_SETTINGS)
        ]

    def test_cloning_a_marker_without_use_is_refused(self, acme, python_tool, no_use_user):
        source = _surface(acme, python_tool, MARKER_SETTINGS)

        with pytest.raises(SecretUseDeniedError):
            SurfaceService.clone_surface(
                source,
                name="transfer-clone",
                owner_agent=None,
                user=no_use_user,
                file_access=_FileAccessCopy.for_user(no_use_user, acme.pk),
            )

    def test_cloning_plain_settings_without_use_is_allowed(
        self, acme, python_tool, no_use_user
    ):
        source = _surface(acme, python_tool, {"db_uri": "postgres://plain"})

        clone = SurfaceService.clone_surface(
            source,
                name="transfer-clone",
                owner_agent=None,
                user=no_use_user,
                file_access=_FileAccessCopy.for_user(no_use_user, acme.pk),
        )

        assert _connection_fields(clone)[0][2] == {"db_uri": "postgres://plain"}


def _exported_entry(surface):
    strategy = SurfaceStrategy()
    return json.loads(json.dumps(strategy.export_entity(strategy.get_instance(surface.pk))))


def _tool_mapper(python_tool):
    id_mapper = IDMapper()
    id_mapper.map(EntityType.PYTHON_CODE_TOOL, python_tool.pk, python_tool.pk, was_created=False)
    return id_mapper


@pytest.mark.django_db
class TestExportImport:
    def test_export_carries_the_connection_fields(self, acme, python_tool):
        entry = _exported_entry(_surface(acme, python_tool, MARKER_SETTINGS))

        (connection,) = entry["tools"][EntityType.PYTHON_CODE_TOOL]
        assert connection == {
            "python_tool_id": python_tool.pk,
            "mode": "allow",
            "name": "production_db",
            "description": "Read production.",
            "settings": MARKER_SETTINGS,
        }

    def test_import_recreates_the_connection(self, acme, python_tool, admin_acme):
        entry = _exported_entry(_surface(acme, python_tool, MARKER_SETTINGS))

        imported = SurfaceStrategy().create_entity(
            entry, _tool_mapper(python_tool), org_id=acme.id, user=admin_acme
        )

        assert _connection_fields(imported) == [
            ("production_db", "Read production.", MARKER_SETTINGS)
        ]

    def test_importing_a_marker_without_use_is_refused(self, acme, python_tool, no_use_user):
        entry = _exported_entry(_surface(acme, python_tool, MARKER_SETTINGS))

        with pytest.raises(ValidationError):
            SurfaceStrategy().create_entity(
                entry, _tool_mapper(python_tool), org_id=acme.id, user=no_use_user
            )

    def test_file_from_before_connections_imports_with_empty_fields(
        self, acme, python_tool, admin_acme
    ):
        entry = _exported_entry(_surface(acme, python_tool, {}))
        entry["tools"][EntityType.PYTHON_CODE_TOOL] = [
            {"python_tool_id": python_tool.pk, "mode": "allow"}
        ]

        imported = SurfaceStrategy().create_entity(
            entry, _tool_mapper(python_tool), org_id=acme.id, user=admin_acme
        )

        assert _connection_fields(imported) == [("", "", {})]

    def test_surface_is_reused_only_when_its_connections_match(self, acme, python_tool):
        surface = _surface(acme, python_tool, {"db_uri": "postgres://a"})
        entry = _exported_entry(surface)
        strategy = SurfaceStrategy()

        assert strategy.find_existing(entry, _tool_mapper(python_tool), org_id=acme.id) == surface

        surface.python_tools.update(settings={"db_uri": "postgres://b"})

        assert strategy.find_existing(entry, _tool_mapper(python_tool), org_id=acme.id) is None
