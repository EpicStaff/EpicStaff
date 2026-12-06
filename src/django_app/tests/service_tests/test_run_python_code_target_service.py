"""RunPythonCodeService.run_target owns the whole test-run of a code slot: the
org-scoped lookup, the slot's real-run payload, secrets and the submit to the
sandbox. Only the sandbox itself is replaced (`sandbox_intake`)."""

import pytest
from proxies.sandbox.models import SandboxVenvBinding

from rbac.models import Organization
from tables.exceptions import CodeRunTargetNotFoundError
from tables.models import Graph, PythonCode, PythonCodeResult, PythonNode
from tables.models.graph_models import ClassificationDecisionTableNode
from tables.services import code_run_targets
from tables.services.code_run_targets import CodeRunTarget
from tables.services.converter_service import ConverterService
from tables.services.machine_file_access.compiler import (
    CompiledFileAccess,
    register_storage_access,
)
from tables.services.run_python_code_service import RunPythonCodeService

TEST_ONLY_SLOT = "test_only_pre_computation"


@pytest.fixture
def org(db):
    return Organization.objects.create(name="Org run target service")


@pytest.fixture
def other_org(db):
    return Organization.objects.create(name="Org run target service other")


@pytest.fixture
def graph(org):
    return Graph.objects.create(name="run-target-service", org=org)


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(
        email="run-target-service@example.com", password="StrongPass123!"
    )


@pytest.fixture
def service():
    return RunPythonCodeService()


@pytest.fixture
def pre_computation_slot(monkeypatch):
    """A registry entry over a nullable slot, the shape a pre-computation target
    has. Test-only: no real entry for this slot exists yet."""
    monkeypatch.setitem(
        code_run_targets.CODE_RUN_TARGETS,
        TEST_ONLY_SLOT,
        CodeRunTarget(
            model=ClassificationDecisionTableNode,
            code_field="pre_python_code",
            build_payload=lambda node, _storage_path, storage_access_by_key: (
                ConverterService().convert_python_code_to_pydantic(
                    node.pre_python_code,
                    # A slot with an empty file access list, registered as a real target does.
                    storage_access_key=register_storage_access(
                        CompiledFileAccess(entries=()), storage_access_by_key
                    ),
                )
            ),
        ),
    )


def _submitted_tasks(sandbox_intake):
    return sandbox_intake.bodies


@pytest.mark.django_db
def test_python_node_runs_in_the_same_venv_as_a_real_run(service, org, graph, user, sandbox_intake):
    """And the sandbox is told the id it knows, not the binding's.

    The binding pk and the upstream id are different numbers here on purpose: the
    sandbox has no idea what a binding is, so sending the wrong one would silently
    run the code in another environment, or in none.
    """
    venv = SandboxVenvBinding.objects.create(org_id=org.id, resource_id="4711")
    python_code = PythonCode.objects.create(
        code="def main(): return 1", entrypoint="main", venv=venv
    )
    node = PythonNode.objects.create(graph=graph, python_code=python_code)
    real_run_venv_id = (
        ConverterService()
        .convert_python_node_to_pydantic(node, graph_id=graph.pk, session_id=1)
        .python_code.venv_id
    )

    service.run_target(
        target_type="python_node",
        target_id=node.pk,
        variables={},
        organization_id=org.id,
        user=user,
    )

    [task] = _submitted_tasks(sandbox_intake)
    assert task["venv_id"] == real_run_venv_id == 4711
    assert task["venv_id"] != venv.pk


@pytest.mark.django_db
def test_target_in_another_org_raises_not_found(
    service, other_org, graph, user, sandbox_intake
):
    python_code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
    node = PythonNode.objects.create(graph=graph, python_code=python_code)

    with pytest.raises(CodeRunTargetNotFoundError) as raised:
        service.run_target(
            target_type="python_node",
            target_id=node.pk,
            variables={},
            organization_id=other_org.id,
            user=user,
        )

    assert raised.value.target_id == node.pk
    assert sandbox_intake.bodies == []
    assert not PythonCodeResult.objects.exists()


@pytest.mark.django_db
def test_empty_slot_raises_not_found(
    service, org, graph, user, sandbox_intake, pre_computation_slot
):
    node = ClassificationDecisionTableNode.objects.create(
        graph=graph, node_name="cdt_without_pre", pre_python_code=None
    )

    with pytest.raises(CodeRunTargetNotFoundError):
        service.run_target(
            target_type=TEST_ONLY_SLOT,
            target_id=node.pk,
            variables={},
            organization_id=org.id,
            user=user,
        )

    assert sandbox_intake.bodies == []
    assert not PythonCodeResult.objects.exists()


@pytest.mark.django_db
def test_filled_slot_runs_and_records_that_slots_code(
    service, org, graph, user, sandbox_intake, pre_computation_slot
):
    pre_code = PythonCode.objects.create(code="def main(): return 'pre'", entrypoint="main")
    node = ClassificationDecisionTableNode.objects.create(
        graph=graph, node_name="cdt_with_pre", pre_python_code=pre_code
    )

    execution_id = service.run_target(
        target_type=TEST_ONLY_SLOT,
        target_id=node.pk,
        variables={},
        organization_id=org.id,
        user=user,
    )

    [task] = _submitted_tasks(sandbox_intake)
    assert task["code"] == pre_code.code
    assert PythonCodeResult.objects.get(execution_id=execution_id).python_code_id == pre_code.pk
