"""Restoring code whose virtual environment is in the recycle bin.

Nothing live may point at a binned venv, so a tool or a flow whose code runs in one is
refused until the venv is back. Code whose venv was deleted for good has no venv any more
and comes back in the default environment.
"""

import pytest
from rest_framework import status

from tables.models import Graph, PythonCode
from tables.models.graph_models import PythonNode
from tests.error_envelope import error_codes, error_text
from tests.sandbox_fake import patched_sandbox
from tools.models import PythonCodeTool

REFUSAL = "Restore the virtual environment 'data' first."


@pytest.fixture
def sandbox():
    with patched_sandbox() as fake:
        yield fake


def _code(venv) -> PythonCode:
    return PythonCode.objects.create(code="def main(): return 1", entrypoint="main", venv=venv)


def _binned_tool(org, venv) -> PythonCodeTool:
    tool = PythonCodeTool.objects.create(python_code=_code(venv), org_id=org.id, name="Extract", description="")
    tool.delete()
    return tool


@pytest.mark.django_db
def test_a_tool_whose_venv_is_binned_is_not_restored(auth_client, default_org, sandbox):
    venv = sandbox.add_venv(default_org, "data")
    tool = _binned_tool(default_org, venv)
    auth_client.delete(f"/api/venvs/{venv.pk}/")

    response = auth_client.post(f"/api/python-code-tool/{tool.pk}/restore/")

    assert response.status_code == status.HTTP_409_CONFLICT
    assert error_codes(response.data) == ["venv_in_recycle_bin"]
    assert error_text(response.data) == REFUSAL
    assert PythonCodeTool.deleted_objects.filter(pk=tool.pk).exists()


@pytest.mark.django_db
def test_a_bulk_restore_reports_the_tool_as_failed(auth_client, default_org, sandbox):
    venv = sandbox.add_venv(default_org, "data")
    tool = _binned_tool(default_org, venv)
    auth_client.delete(f"/api/venvs/{venv.pk}/")

    response = auth_client.post(
        "/api/python-code-tool/recycle-bin/restore/", {"ids": [tool.pk]}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.data["restored"] == []
    assert [(failure["id"], failure["message"]) for failure in response.data["failed"]] == [
        (tool.pk, REFUSAL)
    ]


@pytest.mark.django_db
def test_a_flow_whose_python_node_runs_in_a_binned_venv_is_not_restored(auth_client, default_org, sandbox):
    venv = sandbox.add_venv(default_org, "data")
    graph = Graph.objects.create(name="Flow", org=default_org)
    PythonNode.objects.create(graph=graph, python_code=_code(venv), node_name="Transform")
    graph.delete()
    auth_client.delete(f"/api/venvs/{venv.pk}/")

    response = auth_client.post(f"/api/graphs/{graph.pk}/restore/")

    assert response.status_code == status.HTTP_409_CONFLICT
    assert error_codes(response.data) == ["venv_in_recycle_bin"]
    assert Graph.deleted_objects.filter(pk=graph.pk).exists()


@pytest.mark.django_db
def test_code_whose_venv_was_purged_comes_back_in_the_default_environment(
    auth_client, superadmin_client_with_org, default_org, sandbox
):
    venv = sandbox.add_venv(default_org, "data")
    tool = _binned_tool(default_org, venv)
    auth_client.delete(f"/api/venvs/{venv.pk}/")
    assert superadmin_client_with_org.delete(f"/api/venvs/{venv.pk}/purge/").status_code == status.HTTP_204_NO_CONTENT

    response = auth_client.post(f"/api/python-code-tool/{tool.pk}/restore/")

    assert response.status_code == status.HTTP_200_OK
    tool.refresh_from_db()
    assert tool.python_code.venv_id is None
