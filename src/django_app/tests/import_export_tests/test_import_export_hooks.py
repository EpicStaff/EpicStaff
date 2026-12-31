"""Each import/export registry refuses a second registration of the same callable or key.

Owner apps fill these registries from their `ready()`. A callable registered twice would run
twice on every import or export, and a key registered twice would silently replace the
first owner's job definition, upload route or composite entity, so the second registration
raises instead. An import a guard refuses runs no import setup. A composite main entity
names itself by its registered display name in the error a file of another main entity gets.

Every module-level list and dict of the registry's module is swapped for a copy during each
test, so the registrations made here never reach the real registries.
"""

import copy
import importlib
from types import ModuleType

import pytest
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError

from import_export.registry import entity_registry
from import_export.services.import_export_service import ViewSetImportExportService
from import_export.services.import_service import ImportService
from rbac.access.effective import EffectivePermissions
from tests.helpers import data_to_json_file

NO_PERMISSIONS = EffectivePermissions(is_superadmin=False, role=None, by_resource={})


class _QuerySerializer(serializers.Serializer):
    pass


def _isolate_registries(monkeypatch, module: ModuleType) -> None:
    for name, value in list(vars(module).items()):
        if type(value) in (list, dict):
            monkeypatch.setattr(module, name, copy.copy(value))


def _registry_module(monkeypatch, module_name: str) -> ModuleType:
    module = importlib.import_module(module_name)
    _isolate_registries(monkeypatch, module)
    return module


def _import_guard(context):
    return None


def _import_pre_transform(export_data, *, organization_id):
    return export_data


def _import_setup(id_mapper, context):
    return None


def _import_opening_step(id_mapper, export_data):
    return None


def _export_post_processor(export_data, *, policy):
    return export_data


def _export_exclusion(entity_type, entity_id, *, policy):
    return None


def _review_section(data, *, org_id, user, effective_permissions):
    return {}


@pytest.mark.parametrize(
    ("register_function_name", "callable_registered"),
    [
        ("register_import_guard", _import_guard),
        ("register_import_pre_transform", _import_pre_transform),
        ("register_import_setup", _import_setup),
        ("register_import_opening_step", _import_opening_step),
        ("register_export_post_processor", _export_post_processor),
        ("register_export_exclusion", _export_exclusion),
    ],
)
def test_a_hook_registry_refuses_the_same_callable_twice(
    monkeypatch, register_function_name, callable_registered
):
    hooks = _registry_module(monkeypatch, "import_export.hooks")
    register = getattr(hooks, register_function_name)

    register(callable_registered)

    with pytest.raises(ValueError):
        register(callable_registered)


def test_the_review_section_registry_refuses_the_same_section_twice(monkeypatch):
    inspect_service = _registry_module(monkeypatch, "import_export.services.inspect_service")

    inspect_service.register_review_section(_review_section)

    with pytest.raises(ValueError):
        inspect_service.register_review_section(_review_section)


def test_an_import_a_guard_refuses_on_the_prepared_file_runs_no_import_setup(monkeypatch):
    hooks = _registry_module(monkeypatch, "import_export.hooks")
    setups_run = []

    def refuse_the_prepared_file(context):
        if context.stage == "after_prepare":
            raise PermissionDenied("test-only refusal")

    hooks.register_import_guard(refuse_the_prepared_file)
    hooks.register_import_setup(lambda id_mapper, context: setups_run.append(context))

    with pytest.raises(PermissionDenied, match="test-only refusal"):
        ImportService(entity_registry).import_data(
            {"main_entity": "Graph", "version": 3, "Graph": []}, "Graph"
        )

    assert setups_run == []


def test_the_export_definition_registry_refuses_the_same_main_entity_twice(monkeypatch):
    export_definitions = _registry_module(
        monkeypatch, "import_export.transfer_jobs.export_definitions"
    )

    class _TestOnlyExportDefinition(export_definitions.ExportJobDefinition):
        main_entity = "TestOnlyMainEntity"
        file_prefix = "test-only"
        plural_label = "test-only items"

        def scoped_queryset(self, *, user, org_id):
            raise NotImplementedError

        def item_name(self, instance):
            raise NotImplementedError

        def write_archive(self, *args, **kwargs):
            raise NotImplementedError

    definition = _TestOnlyExportDefinition()

    export_definitions.register_export_definition("TestOnlyMainEntity", definition)

    with pytest.raises(ValueError):
        export_definitions.register_export_definition("TestOnlyMainEntity", definition)


def test_the_import_job_route_registry_refuses_the_same_path_twice(monkeypatch):
    upload_view = _registry_module(
        monkeypatch, "import_export.views.transfer_import_upload_view"
    )
    path = "/api/test-only-items/import-jobs/"

    upload_view.register_import_job_route(
        path, _QuerySerializer, "TestOnlyMainEntity", has_sync_import=False
    )

    with pytest.raises(ValueError):
        upload_view.register_import_job_route(
            path, _QuerySerializer, "TestOnlyMainEntity", has_sync_import=False
        )


def test_the_composite_main_entity_registry_refuses_the_same_main_entity_twice(monkeypatch):
    hooks = _registry_module(monkeypatch, "import_export.hooks")
    entity_types = ("TestOnlyPart", "TestOnlyOtherPart")

    hooks.register_composite_main_entity(
        "TestOnlyMainEntity", entity_types, display_name="test-only items"
    )

    with pytest.raises(ValueError):
        hooks.register_composite_main_entity(
            "TestOnlyMainEntity", entity_types, display_name="test-only items"
        )


def test_a_file_of_another_main_entity_is_refused_naming_the_composites_display_name(
    monkeypatch,
):
    hooks = _registry_module(monkeypatch, "import_export.hooks")
    hooks.register_composite_main_entity(
        "TestOnlyBundle", ("TestOnlyPart", "TestOnlyOtherPart"), display_name="widget bundle"
    )
    graph_file = data_to_json_file(
        {"main_entity": "Graph", "version": 3, "Graph": []}, filename="export.json"
    )

    with pytest.raises(ValidationError) as raised:
        ViewSetImportExportService("TestOnlyBundle").inspect_entity(
            graph_file, user=None, effective_permissions=NO_PERMISSIONS
        )

    assert raised.value.detail == ["This file contains no widget bundle export."]
