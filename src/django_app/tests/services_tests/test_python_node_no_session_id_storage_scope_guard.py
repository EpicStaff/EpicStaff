"""A python node converted without a session (subgraph conversion) and without graph
storage gets no storage paths, and the credential scope guard refuses to mint storage
credentials for it without leaking internal diagnostics to the client."""

import pytest

from rbac.models import Organization
from storage_credentials.exceptions import CredentialScopeValidationError
from storage_credentials.services.scope_validator import CredentialScopeValidator
from tables.models import Graph, PythonCode, PythonNode
from tables.services.converter_service import ConverterService


@pytest.mark.django_db
def test_a_python_node_without_session_or_graph_storage_gets_no_storage_credentials():
    org = Organization.objects.create(name="Org Latent")
    graph = Graph.objects.create(name="g-latent", org=org)
    code = PythonCode.objects.create(code="def main(**kw): return kw")
    node = PythonNode.objects.create(graph=graph, python_code=code)

    data = ConverterService().convert_python_node_to_pydantic(
        node, graph_id=graph.pk, session_id=None
    )

    assert data.python_code.storage_allowed_paths == []
    assert data.python_code.storage_org_prefix == f"org_{org.pk}"
    assert data.python_code.org_id == org.pk
    with pytest.raises(CredentialScopeValidationError) as exc_info:
        CredentialScopeValidator().validate(
            org_id=data.python_code.org_id,
            storage_org_prefix=data.python_code.storage_org_prefix,
            storage_allowed_paths=data.python_code.storage_allowed_paths,
        )
    # The internal diagnostic is logged server-side, never shipped to the API consumer.
    assert "session_id" not in str(exc_info.value)
    assert "GraphStorageFile" not in str(exc_info.value)
