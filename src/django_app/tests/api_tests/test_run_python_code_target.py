"""POST /api/run-python-code/ with `target`: test mode runs a node's code slot
with the payload a real run would send — storage scope, org_id and secrets —
while the legacy `python_code_id` path keeps running the bare code.

Real view, service, converter and secret resolver. The sandbox is replaced by a
recording HTTP intake (`sandbox_intake`), so the submitted body is what is
asserted, and so is minting storage credentials (`minted_credentials`), which
would otherwise need the organization's storage admin account in the object
store."""

import pytest
from django.utils import timezone
from src.shared.models.storage_scope import StorageAccessEntry, StorageAction, StorageCredentials
from storage_credentials.services.session_credential_service import session_credential_service

from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.models import (
    Graph,
    GraphStorageFilePermission,
    PythonCode,
    PythonCodeResult,
    PythonNode,
)
from tables.models.graph_models import StorageFile, WebhookTriggerNode
from tables.services.machine_file_access.file_access_entries import CompiledFileAccess
from tables.services.secrets import secret_service
from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.sealed_values import open_sealed_values
from tests.error_envelope import details_by_attr, error_text

URL = "/api/run-python-code/"
PLAINTEXT = "sk-target-run-abc123"


@pytest.fixture
def minted_credentials(monkeypatch):
    """Stand in for minting a test run's storage credentials; records each scope asked for."""
    requested_scopes = []

    def issue_for_test_run(python_code_result, *, access, org_id, own_paths):
        requested_scopes.append({"access": access, "org_id": org_id, "own_paths": own_paths})
        return StorageCredentials(access_key="test-access-key", secret_key="test-secret-key")

    monkeypatch.setattr(session_credential_service, "issue_for_test_run", issue_for_test_run)
    return requested_scopes


@pytest.fixture
def acme_client(client_as, member_only, acme):
    client = client_as(member_only)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return client


@pytest.fixture
def acme_graph(acme):
    return Graph.objects.create(name="acme-target-run", org=acme)


@pytest.fixture
def beta_graph(beta):
    return Graph.objects.create(name="beta-target-run", org=beta)


@pytest.fixture
def input_row(acme, acme_graph):
    """A row of the flow's Flow files giving View of one file."""
    return GraphStorageFilePermission.objects.create(
        graph=acme_graph,
        storage_file=StorageFile.objects.create(org=acme, name="input.csv", path="docs/input.csv"),
        permissions=int(Permission.READ),
    )


@pytest.fixture
def unpicked_row(acme, acme_graph):
    """A row of the same flow that the node does not pick."""
    return GraphStorageFilePermission.objects.create(
        graph=acme_graph,
        storage_file=StorageFile.objects.create(org=acme, name="other.csv", path="docs/other.csv"),
        permissions=int(Permission.READ | Permission.UPDATE),
    )


VIEW_INPUT = CompiledFileAccess(
    entries=(
        StorageAccessEntry(
            path="docs/input.csv", allowed_actions={StorageAction.READ}, denied_actions=set()
        ),
    )
)


def _python_node(graph, code="def main(): return 1"):
    python_code = PythonCode.objects.create(code=code, entrypoint="main")
    return PythonNode.objects.create(graph=graph, python_code=python_code)


def _run_target(client, target_type, target_id, variables=None):
    return client.post(
        URL,
        {"target": {"type": target_type, "id": target_id}, "variables": variables or {}},
        format="json",
    )


def _webhook_trigger_node(graph):
    python_code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
    return WebhookTriggerNode.objects.create(
        graph=graph, node_name="webhook_entry", python_code=python_code
    )


NODE_KINDS = [("python_node", _python_node), ("webhook_trigger_node", _webhook_trigger_node)]


@pytest.mark.django_db
class TestNodeTarget:
    @pytest.mark.parametrize(("target_type", "make_node"), NODE_KINDS, ids=[kind for kind, _ in NODE_KINDS])
    def test_storage_node_gets_its_picked_rows_and_its_test_run_folder(
        self,
        acme_client,
        acme,
        acme_graph,
        input_row,
        unpicked_row,
        member_only,
        sandbox_intake,
        minted_credentials,
        target_type,
        make_node,
    ):
        node = make_node(acme_graph)
        node.graph_storage_file_permissions.add(input_row)

        response = _run_target(acme_client, target_type, node.id, {"x": 1})

        assert response.status_code == 200, response.data
        [task] = sandbox_intake.bodies
        own_folder = f"test-runs/{target_type}-{node.id}/"
        assert task["use_storage"] is True
        assert task["storage_allowed_paths"] == ["docs/input.csv", own_folder]
        assert task["storage_org_prefix"] == f"org_{acme.id}"
        assert task["storage_credentials"]["access_key"] == "test-access-key"
        assert minted_credentials == [
            {
                "access": VIEW_INPUT,
                "org_id": acme.id,
                "own_paths": [own_folder],
            }
        ]
        assert task["global_kwargs"]["org_id"] == acme.id
        assert task["session_id"] is None
        assert task["func_kwargs"] == {"x": 1}
        assert task["execution_id"] == response.data["execution_id"]
        result = PythonCodeResult.objects.get(execution_id=response.data["execution_id"])
        assert (result.python_code_id, result.org_id, result.created_by, result.status) == (
            node.python_code_id,
            acme.id,
            member_only,
            PythonCodeResult.Status.PENDING,
        )


    def test_declared_secret_reaches_the_sandbox_message(
        self, acme_client, acme, acme_graph, sandbox_intake, minted_credentials
    ):
        secret = secret_service.create(text=PLAINTEXT, org=acme, name="TARGET_KEY")
        node = _python_node(acme_graph, code='def main(): return get_secret("TARGET_KEY")')
        node.python_code.secrets.set([secret])

        response = _run_target(acme_client, "python_node", node.id)

        assert response.status_code == 200, response.data
        [task] = sandbox_intake.bodies
        assert open_sealed_values(task["secrets"]) == {"TARGET_KEY": PLAINTEXT}

    def test_undeclared_secret_is_rejected_before_anything_is_written(
        self, acme_client, acme, acme_graph, sandbox_intake
    ):
        secret_service.create(text=PLAINTEXT, org=acme, name="TARGET_KEY")
        node = _python_node(acme_graph, code='def main(): return get_secret("TARGET_KEY")')

        response = _run_target(acme_client, "python_node", node.id)

        assert response.status_code == 400
        assert "TARGET_KEY" in str(response.data)
        assert sandbox_intake.bodies == []
        assert not PythonCodeResult.objects.exists()


@pytest.mark.django_db
class TestSandboxRefusesTheSubmission:
    """A refused submission produces no result on the result channel, so the
    PENDING row would never be completed by anything."""

    @pytest.mark.parametrize("status_code", [500, 503], ids=["refused", "full"])
    def test_the_result_is_marked_error_instead_of_staying_pending(
        self, acme_client, acme_graph, sandbox_intake, minted_credentials, status_code
    ):
        sandbox_intake.status_code = status_code
        node = _python_node(acme_graph)

        response = _run_target(acme_client, "python_node", node.id)

        assert response.status_code == 200, response.data
        result = PythonCodeResult.objects.get(execution_id=response.data["execution_id"])
        assert result.status == PythonCodeResult.Status.ERROR
        assert result.finished_at is not None
        # A full sandbox is not retried while the user waits on the request.
        assert len(sandbox_intake.bodies) == 1

    def test_a_refused_request_shows_the_sandboxs_reasons(
        self, acme_client, acme_graph, sandbox_intake, minted_credentials
    ):
        sandbox_intake.status_code = 400
        sandbox_intake.error_body = {
            "type": "client_error",
            "errors": [
                {"code": "validation_error", "detail": "use_storage requires storage_org_prefix", "attr": None},
                {"code": "validation_error", "detail": "entrypoint must be a function name", "attr": "entrypoint"},
            ],
        }
        node = _python_node(acme_graph)

        response = _run_target(acme_client, "python_node", node.id)

        assert response.status_code == 200, response.data
        result = PythonCodeResult.objects.get(execution_id=response.data["execution_id"])
        assert result.status == PythonCodeResult.Status.ERROR
        assert "use_storage requires storage_org_prefix" in result.stderr
        assert "entrypoint must be a function name" in result.stderr


@pytest.mark.django_db
class TestTargetLookupIsOrgScoped:
    @pytest.mark.parametrize(("target_type", "make_node"), NODE_KINDS, ids=[kind for kind, _ in NODE_KINDS])
    def test_node_of_another_org_is_not_found(self, acme_client, beta_graph, sandbox_intake, target_type, make_node):
        node = make_node(beta_graph)

        response = _run_target(acme_client, target_type, node.id)

        assert response.status_code == 400
        assert details_by_attr(response.data) == {"target": [f'Invalid pk "{node.id}" - object does not exist.']}
        assert sandbox_intake.bodies == []
        assert not PythonCodeResult.objects.exists()

    def test_soft_deleted_node_is_not_found(self, acme_client, acme_graph, sandbox_intake):
        node = _python_node(acme_graph)
        PythonNode.all_objects.filter(pk=node.pk).update(active=False, soft_deleted_at=timezone.now())

        response = _run_target(acme_client, "python_node", node.id)

        assert response.status_code == 400
        assert "does not exist" in error_text(response.data)
        assert sandbox_intake.bodies == []

    def test_caller_without_flows_update_is_denied(
        self, client_as, django_user_model, acme, acme_graph, role_viewer, sandbox_intake
    ):
        viewer = django_user_model.objects.create_user(
            email="viewer-target-run@example.com", password="StrongPass123!"
        )
        OrganizationUser.objects.create(user=viewer, org=acme, role=role_viewer)
        client = client_as(viewer)
        client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
        node = _python_node(acme_graph)

        response = _run_target(client, "python_node", node.id)

        assert response.status_code == 403
        assert sandbox_intake.bodies == []


@pytest.mark.django_db
class TestRequestShape:
    @pytest.mark.parametrize("names_target, names_code", [(True, True), (False, False)], ids=["both", "neither"])
    def test_exactly_one_of_target_and_python_code_id_is_required(
        self, acme_client, acme_graph, sandbox_intake, names_target, names_code
    ):
        node = _python_node(acme_graph)
        body = {"variables": {}}
        if names_target:
            body["target"] = {"type": "python_node", "id": node.id}
        if names_code:
            body["python_code_id"] = node.python_code_id

        response = acme_client.post(URL, body, format="json")

        assert response.status_code == 400
        assert sandbox_intake.bodies == []

    def test_legacy_python_code_id_runs_bare_code_without_storage(
        self, acme_client, acme_graph, sandbox_intake
    ):
        node = _python_node(acme_graph)

        response = acme_client.post(
            URL, {"python_code_id": node.python_code_id, "variables": {"x": 1}}, format="json"
        )

        assert response.status_code == 200, response.data
        [task] = sandbox_intake.bodies
        # The bare run has no venv of its own: null means the sandbox's default.
        assert task["venv_id"] is None
        assert task["use_storage"] is False
        assert task["storage_allowed_paths"] == []
        assert task["storage_credentials"] is None
        assert "org_id" not in task["global_kwargs"]
        assert task["func_kwargs"] == {"x": 1}


def _run_code_of(client, node, named_by):
    """Run the node's code, naming it by its target slot or by its PythonCode id."""
    if named_by == "target":
        target_type = "webhook_trigger_node" if isinstance(node, WebhookTriggerNode) else "python_node"
        return _run_target(client, target_type, node.id)
    return client.post(URL, {"python_code_id": node.python_code_id, "variables": {}}, format="json")


EDITOR = Permission.READ | Permission.UPDATE


@pytest.mark.django_db
class TestTriggerNodeCodeNeedsRun:
    """A trigger node's code runs need flows:use on top of flows:update, however
    the request names the code."""

    @pytest.mark.parametrize(
        ("named_by", "flows_permissions", "via_api_key", "expected_status"),
        [
            pytest.param("target", EDITOR, False, 403, id="target-update-without-use"),
            pytest.param("python_code_id", EDITOR, False, 403, id="code-id-update-without-use"),
            pytest.param("python_code_id", EDITOR, True, 403, id="code-id-api-key-update-without-use"),
            pytest.param("target", Permission.READ | Permission.USE, False, 403, id="use-without-update"),
            pytest.param("target", EDITOR | Permission.USE, False, 200, id="update-and-use"),
            pytest.param("python_code_id", EDITOR | Permission.USE, True, 200, id="code-id-api-key-update-and-use"),
        ],
    )
    def test_webhook_trigger_code(
        self,
        custom_role_client,
        acme,
        acme_graph,
        sandbox_intake,
        minted_credentials,
        named_by,
        flows_permissions,
        expected_status,
        via_api_key,
    ):
        client = custom_role_client(
            acme, {ResourceType.FLOWS: flows_permissions}, "code-caller", via_api_key=via_api_key
        )
        node = _webhook_trigger_node(acme_graph)

        response = _run_code_of(client, node, named_by)

        assert response.status_code == expected_status, response.data
        if expected_status == 403:
            if named_by == "python_code_id" and flows_permissions == EDITOR:
                # Named by its code, the flow that holds it is asked: the role may
                # edit that flow and lacks Run on it.
                assert response.data["errors"][0]["code"] == "entity_permission_denied"
                assert response.data["errors"][0]["context"]["denied_entities"] == [
                    {
                        "entity_type": "flow",
                        "id": acme_graph.id,
                        "name": acme_graph.name,
                        "action": "use",
                    }
                ]
            else:
                assert response.data["errors"][0]["code"] == "permission_denied"
            assert not sandbox_intake.bodies
            assert not PythonCodeResult.objects.exists()
        else:
            assert len(sandbox_intake.bodies) == 1
            assert PythonCodeResult.objects.get(
                execution_id=response.data["execution_id"]
            ).python_code_id == node.python_code_id

    def test_python_node_code_needs_no_use(self, custom_role_client, acme, acme_graph, sandbox_intake):
        client = custom_role_client(acme, {ResourceType.FLOWS: EDITOR}, "code-python")
        node = _python_node(acme_graph)

        response = _run_code_of(client, node, "python_code_id")

        assert response.status_code == 200, response.data

    def test_trigger_target_without_use_is_denied_before_the_lookup(
        self, custom_role_client, acme, sandbox_intake
    ):
        """The slot type alone decides the USE gate, so the 403 says nothing about the id."""
        client = custom_role_client(acme, {ResourceType.FLOWS: EDITOR}, "code-no-use")

        response = _run_target(client, "webhook_trigger_node", 999_999)

        assert response.status_code == 403, response.data
        assert response.data["errors"][0]["code"] == "permission_denied"

    def test_foreign_trigger_code_by_python_code_id_stays_not_found_without_use(
        self, custom_role_client, acme, beta_graph, sandbox_intake
    ):
        """By `python_code_id` the USE gate runs after the visibility check, so another
        org's trigger code is the endpoint's usual "does not exist", not the USE 403."""
        client = custom_role_client(acme, {ResourceType.FLOWS: EDITOR}, "code-id-xorg")
        node = _webhook_trigger_node(beta_graph)

        response = _run_code_of(client, node, "python_code_id")

        assert response.status_code == 400, response.data
        assert "does not exist" in error_text(response.data)
        assert not sandbox_intake.bodies
