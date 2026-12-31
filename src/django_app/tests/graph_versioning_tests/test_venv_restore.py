"""Restoring a GraphVersion whose nodes carry a custom venv keeps an in-org venv and clears
any other with a warning. It used to 500 (`remap_python_code_venv` raised `ValueError`)
because `validate_dependencies` had no `EntityType.VENV` entry at all."""

import pytest

from proxies.sandbox.models import SandboxVenvBinding
from import_export.enums import EntityType
from tables.models import GraphVersion, PythonCode, PythonNode
from tables.models.graph_models import ClassificationDecisionTableNode
from tests.fixtures import *  # noqa: F401,F403
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


def _restore(service, graph, version):
    graph.refresh_from_db()
    return service.restore_version(version, expected_save_version=graph.save_version)["warnings"]


def _venv_ref_cleared_warnings(warnings):
    return [w for w in warnings if w["type"] == "venv_ref_cleared"]


@pytest.mark.parametrize("recorded_in_dependencies", [True, False], ids=["recorded", "pre-venv-version"])
@pytest.mark.django_db
def test_restore_keeps_python_node_on_live_in_org_venv(
    service, graph, default_org, recorded_in_dependencies
):
    """A version saved before venvs were collected has no "Venv" dependency key, but
    the node's venv id must still resolve against its own org."""
    venv = SandboxVenvBinding.objects.create(org_id=default_org.id, resource_id="1")
    python_code = PythonCode.objects.create(code="def main(): pass", venv=venv)
    PythonNode.objects.create(graph=graph, python_code=python_code, node_name="py")
    version = service.save_version(graph, name="with-venv")
    if not recorded_in_dependencies:
        version.dependencies.pop(EntityType.VENV.value, None)
        version.save(update_fields=["dependencies"])

    warnings = _restore(service, graph, version)

    restored = graph.python_node_list.get(node_name="py")
    assert restored.python_code.venv_id == venv.id
    assert _venv_ref_cleared_warnings(warnings) == []


@pytest.mark.django_db
def test_restore_clears_venv_belonging_to_another_org(service, graph, beta):
    foreign_venv = SandboxVenvBinding.objects.create(org_id=beta.id, resource_id="1")
    python_code = PythonCode.objects.create(code="def main(): pass", venv=foreign_venv)
    PythonNode.objects.create(graph=graph, python_code=python_code, node_name="py")
    version = service.save_version(graph, name="foreign-venv")

    warnings = _restore(service, graph, version)

    restored = graph.python_node_list.get(node_name="py")
    assert restored.python_code.venv_id is None
    assert [(w["node_id"], w["missing_id"]) for w in _venv_ref_cleared_warnings(warnings)] == [
        (restored.id, foreign_venv.id)
    ]


@pytest.mark.django_db
def test_restore_clears_a_venv_that_is_in_the_recycle_bin(service, graph, default_org):
    """A binned venv is not live, so a version brings its code back without it, as for a
    venv deleted for good, and says so."""
    venv = SandboxVenvBinding.objects.create(org_id=default_org.id, resource_id="1")
    python_code = PythonCode.objects.create(code="def main(): pass", venv=venv)
    PythonNode.objects.create(graph=graph, python_code=python_code, node_name="py")
    version = service.save_version(graph, name="binned-venv")
    venv.delete()

    warnings = _restore(service, graph, version)

    restored = graph.python_node_list.get(node_name="py")
    assert restored.python_code.venv_id is None
    assert [w["missing_id"] for w in _venv_ref_cleared_warnings(warnings)] == [venv.id]


@pytest.mark.django_db
def test_restore_clears_both_cdt_slots_independently(service, graph, beta):
    foreign_venv = SandboxVenvBinding.objects.create(org_id=beta.id, resource_id="1")
    pre_code = PythonCode.objects.create(code="def main(): return 1", venv=foreign_venv)
    post_code = PythonCode.objects.create(code="def main(): return 2", venv=foreign_venv)
    ClassificationDecisionTableNode.objects.create(
        graph=graph, node_name="cdt", pre_python_code=pre_code, post_python_code=post_code
    )
    version = service.save_version(graph, name="foreign-cdt-venv")

    warnings = _restore(service, graph, version)

    restored = graph.classification_decision_table_node_list.get(node_name="cdt")
    assert restored.pre_python_code.venv_id is None
    assert restored.post_python_code.venv_id is None
    cleared = _venv_ref_cleared_warnings(warnings)
    assert {(w["node_id"], w["field"], w["missing_id"]) for w in cleared} == {
        (restored.id, "pre_python_code", foreign_venv.id),
        (restored.id, "post_python_code", foreign_venv.id),
    }
    assert len(cleared) == 2


@pytest.mark.django_db
def test_preview_v4_snapshot_clears_synthetic_venv_instead_of_matching_a_real_binding(
    service, graph, default_org
):
    """A v4 snapshot (`libraries`, no `venv`) converts through `v4_to_v5`, which
    invents venv ids starting at 1 — must never collide with a real binding of
    the same id. Goes through the real service pipeline, not a shortcut."""
    SandboxVenvBinding.objects.create(id=1, org_id=default_org.id, resource_id="unrelated-venv")

    version = GraphVersion.objects.create(
        graph=graph,
        org_id=graph.org_id,
        name="legacy-v4",
        snapshot={
            "version": 4,
            "nodes": [
                {
                    "id": 1,
                    "node_type": "PythonNode",
                    "node_name": "py",
                    "python_code": {
                        "code": "def main(): pass",
                        "entrypoint": "main",
                        "global_kwargs": {},
                        "libraries": "requests==2.31.0",
                    },
                }
            ],
            "edge_list": [],
        },
        dependencies={},
    )

    preview = service.preview_version(version)

    restored_node = preview["snapshot"]["nodes"][0]
    assert restored_node["python_code"]["venv"] is None
    assert _venv_ref_cleared_warnings(preview["warnings"])
