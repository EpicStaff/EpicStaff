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
from src.shared.models.storage_scope import StorageAction, StorageCredentials
from storage_credentials.services.session_credential_service import session_credential_service

from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.models import Graph, PythonCode, PythonCodeResult, PythonNode
from tables.models.graph_models import GraphStorageFile, StorageFile, WebhookTriggerNode
from tables.services.secrets import secret_service
from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.sealed_values import open_sealed_values

URL = "/api/run-python-code/"
PLAINTEXT = "sk-target-run-abc123"


@pytest.fixture
def minted_credentials(monkeypatch):
    """Stand in for minting a test run's storage credentials; records each scope asked for."""
    requested_scopes = []

    def issue_for_test_run(
        *, python_code_result, storage_allowed_paths, org_id, own_paths, shared_actions
    ):
        requested_scopes.append(
            {
                "storage_allowed_paths": storage_allowed_paths,
                "org_id": org_id,
                "own_paths": own_paths,
                "shared_actions": shared_actions,
            }
        )
        return StorageCredentials(access_key="test-access-key", secret_key="test-secret-key")

    monkeypatch.setattr(session_credential_service, "issue_for_test_run", issue_for_test_run)
    return requested_scopes


def _submitted_tasks(sandbox_intake):
    return sandbox_intake.bodies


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
def attached_file(acme, acme_graph):
    storage_file = StorageFile.objects.create(org=acme, name="input.csv", path="docs/input.csv")
    GraphStorageFile.objects.create(graph=acme_graph, storage_file=storage_file)
    return storage_file


def _python_node(graph, code="def main(): return 1"):
    python_code = PythonCode.objects.create(code=code, entrypoint="main")
    return PythonNode.objects.create(graph=graph, python_code=python_code)


def _run_target(client, target_type, target_id, variables=None):
    return client.post(
        URL,
        {"target": {"type": target_type, "id": target_id}, "variables": variables or {}},
        format="json",
    )


@pytest.mark.django_db
class TestPythonNodeTarget:
    def test_storage_node_gets_attached_files_and_its_test_run_folder(
        self,
        acme_client,
        acme,
        acme_graph,
        attached_file,
        member_only,
        sandbox_intake,
        minted_credentials,
    ):
        node = _python_node(acme_graph)

        response = _run_target(acme_client, "python_node", node.id, {"x": 1})

        assert response.status_code == 200, response.data
        [task] = _submitted_tasks(sandbox_intake)
        assert task["use_storage"] is True
        assert task["storage_allowed_paths"] == [
            "docs/input.csv",
            f"test-runs/python_node-{node.id}/",
        ]
        assert task["storage_org_prefix"] == f"org_{acme.id}"
        assert task["storage_credentials"]["access_key"] == "test-access-key"
        assert minted_credentials == [
            {
                "storage_allowed_paths": task["storage_allowed_paths"],
                "org_id": acme.id,
                "own_paths": [f"test-runs/python_node-{node.id}/"],
                "shared_actions": frozenset(),
            }
        ]
        assert task["global_kwargs"]["org_id"] == acme.id
        assert task["session_id"] is None
        assert task["func_kwargs"] == {"x": 1}
        assert task["execution_id"] == response.data["execution_id"]
        result = PythonCodeResult.objects.get(execution_id=response.data["execution_id"])
        assert result.python_code_id == node.python_code_id
        assert result.org_id == acme.id
        assert result.created_by == member_only
        assert result.status == PythonCodeResult.Status.PENDING

    def test_test_run_gets_the_actions_of_the_nodes_saved_grant(
        self, acme_client, acme_graph, attached_file, sandbox_intake, minted_credentials
    ):
        node = _python_node(acme_graph)
        PythonNode.objects.filter(pk=node.pk).update(
            storage_grant_read=True, storage_grant_write=True, storage_grant_delete=False
        )

        response = _run_target(acme_client, "python_node", node.id)

        assert response.status_code == 200, response.data
        [requested] = minted_credentials
        assert requested["shared_actions"] == {StorageAction.READ, StorageAction.WRITE}

    def test_storage_node_without_attached_files_still_gets_its_folder(
        self, acme_client, acme_graph, sandbox_intake, minted_credentials
    ):
        node = _python_node(acme_graph)

        response = _run_target(acme_client, "python_node", node.id)

        assert response.status_code == 200, response.data
        [task] = _submitted_tasks(sandbox_intake)
        assert task["storage_allowed_paths"] == [f"test-runs/python_node-{node.id}/"]


    def test_declared_secret_reaches_the_sandbox_message(
        self, acme_client, acme, acme_graph, sandbox_intake, minted_credentials
    ):
        secret = secret_service.create(text=PLAINTEXT, org=acme, name="TARGET_KEY")
        node = _python_node(
            acme_graph, code='def main(): return get_secret("TARGET_KEY")'
        )
        node.python_code.secrets.set([secret])

        response = _run_target(acme_client, "python_node", node.id)

        assert response.status_code == 200, response.data
        [task] = _submitted_tasks(sandbox_intake)
        assert open_sealed_values(task["secrets"]) == {"TARGET_KEY": PLAINTEXT}

    def test_undeclared_secret_is_rejected_before_anything_is_written(
        self, acme_client, acme, acme_graph, sandbox_intake
    ):
        secret_service.create(text=PLAINTEXT, org=acme, name="TARGET_KEY")
        node = _python_node(
            acme_graph, code='def main(): return get_secret("TARGET_KEY")'
        )

        response = _run_target(acme_client, "python_node", node.id)

        assert response.status_code == 400
        assert "TARGET_KEY" in str(response.data)
        assert sandbox_intake.bodies == []
        assert not PythonCodeResult.objects.exists()


def _webhook_trigger_node(graph):
    python_code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
    return WebhookTriggerNode.objects.create(
        graph=graph, node_name="webhook_entry", python_code=python_code
    )


@pytest.mark.django_db
class TestWebhookTriggerNodeTarget:
    def test_storage_node_gets_attached_files_and_its_test_run_folder(
        self, acme_client, acme, acme_graph, attached_file, sandbox_intake, minted_credentials
    ):
        node = _webhook_trigger_node(acme_graph)

        response = _run_target(acme_client, "webhook_trigger_node", node.id)

        assert response.status_code == 200, response.data
        [task] = _submitted_tasks(sandbox_intake)
        assert task["use_storage"] is True
        assert task["storage_allowed_paths"] == [
            "docs/input.csv",
            f"test-runs/webhook_trigger_node-{node.id}/",
        ]
        assert task["storage_org_prefix"] == f"org_{acme.id}"
        assert task["storage_credentials"]["access_key"] == "test-access-key"
        assert minted_credentials == [
            {
                "storage_allowed_paths": task["storage_allowed_paths"],
                "org_id": acme.id,
                "own_paths": [f"test-runs/webhook_trigger_node-{node.id}/"],
                "shared_actions": frozenset(),
            }
        ]
        assert task["global_kwargs"]["org_id"] == acme.id
        assert task["session_id"] is None
        assert PythonCodeResult.objects.get(
            execution_id=response.data["execution_id"]
        ).python_code_id == node.python_code_id



@pytest.mark.django_db
class TestSandboxRefusesTheSubmission:
    """A refused submission produces no result on the result channel, so the
    PENDING row would never be completed by anything."""

    @pytest.mark.parametrize(
        ("status_code", "expected_stderr"),
        [
            (500, "Could not reach the code sandbox for this run."),
            # A full sandbox is not retried while the user waits on the request.
            (503, "The code sandbox is busy; try again in a moment."),
        ],
        ids=["refused", "full"],
    )
    def test_the_result_is_marked_error_instead_of_staying_pending(
        self,
        acme_client,
        acme_graph,
        sandbox_intake,
        minted_credentials,
        status_code,
        expected_stderr,
    ):
        sandbox_intake.status_code = status_code
        node = _python_node(acme_graph)

        response = _run_target(acme_client, "python_node", node.id)

        assert response.status_code == 200, response.data
        result = PythonCodeResult.objects.get(execution_id=response.data["execution_id"])
        assert result.status == PythonCodeResult.Status.ERROR
        assert result.stderr == expected_stderr
        assert result.finished_at is not None
        assert len(sandbox_intake.bodies) == 1


    @pytest.mark.parametrize(
        ("error_body", "expected_stderr"),
        [
            (
                {
                    "type": "client_error",
                    "errors": [
                        {
                            "code": "validation_error",
                            "detail": "Value error, use_storage requires storage_org_prefix",
                            "attr": None,
                        },
                        {
                            "code": "validation_error",
                            "detail": "Value error, entrypoint must be a Python function name",
                            "attr": "entrypoint",
                        },
                    ],
                },
                "Value error, use_storage requires storage_org_prefix\n"
                "Value error, entrypoint must be a Python function name",
            ),
            ({"detail": "rejected"}, "Invalid code execution request."),
        ],
        ids=["sandbox-reasons", "no-reasons"],
    )
    def test_a_refused_request_shows_the_sandboxs_reasons_not_an_outage(
        self, acme_client, acme_graph, sandbox_intake, minted_credentials, error_body, expected_stderr
    ):
        sandbox_intake.status_code = 400
        sandbox_intake.error_body = error_body
        node = _python_node(acme_graph)

        response = _run_target(acme_client, "python_node", node.id)

        assert response.status_code == 200, response.data
        result = PythonCodeResult.objects.get(execution_id=response.data["execution_id"])
        assert result.status == PythonCodeResult.Status.ERROR
        assert result.stderr == expected_stderr


@pytest.mark.django_db
class TestTargetLookupIsOrgScoped:
    def test_node_of_another_org_is_not_found(self, acme_client, beta_graph, sandbox_intake):
        node = _python_node(beta_graph)

        response = _run_target(acme_client, "python_node", node.id)

        assert response.status_code == 400
        assert response.data["message"] == (
            f'target: Invalid pk "{node.id}" - object does not exist.'
        )
        assert sandbox_intake.bodies == []
        assert not PythonCodeResult.objects.exists()

    def test_webhook_trigger_node_of_another_org_is_not_found(
        self, acme_client, beta_graph, sandbox_intake
    ):
        python_code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
        node = WebhookTriggerNode.objects.create(
            graph=beta_graph, node_name="webhook_entry", python_code=python_code
        )

        response = _run_target(acme_client, "webhook_trigger_node", node.id)

        assert response.status_code == 400
        assert "does not exist" in response.data["message"]
        assert sandbox_intake.bodies == []

    def test_soft_deleted_node_is_not_found(self, acme_client, acme_graph, sandbox_intake):
        node = _python_node(acme_graph)
        PythonNode.all_objects.filter(pk=node.pk).update(
            active=False, soft_deleted_at=timezone.now()
        )

        response = _run_target(acme_client, "python_node", node.id)

        assert response.status_code == 400
        assert "does not exist" in response.data["message"]
        assert sandbox_intake.bodies == []

    def test_missing_node_is_not_found(self, acme_client, sandbox_intake):
        response = _run_target(acme_client, "python_node", 999_999)

        assert response.status_code == 400
        assert "does not exist" in response.data["message"]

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
    def test_both_target_and_python_code_id_is_rejected(
        self, acme_client, acme_graph, sandbox_intake
    ):
        node = _python_node(acme_graph)

        response = acme_client.post(
            URL,
            {
                "target": {"type": "python_node", "id": node.id},
                "python_code_id": node.python_code_id,
            },
            format="json",
        )

        assert response.status_code == 400
        assert "exactly one" in response.data["message"]
        assert sandbox_intake.bodies == []

    def test_neither_target_nor_python_code_id_is_rejected(self, acme_client, sandbox_intake):
        response = acme_client.post(URL, {"variables": {}}, format="json")

        assert response.status_code == 400
        assert "exactly one" in response.data["message"]

    def test_unknown_target_type_is_rejected(self, acme_client, acme_graph, sandbox_intake):
        node = _python_node(acme_graph)

        response = _run_target(acme_client, "agent_node", node.id)

        assert response.status_code == 400
        assert "agent_node" in response.data["message"]
        assert sandbox_intake.bodies == []

    def test_legacy_python_code_id_runs_bare_code_without_storage(
        self, acme_client, acme_graph, attached_file, sandbox_intake
    ):
        node = _python_node(acme_graph)

        response = acme_client.post(
            URL, {"python_code_id": node.python_code_id, "variables": {"x": 1}}, format="json"
        )

        assert response.status_code == 200, response.data
        [task] = _submitted_tasks(sandbox_intake)
        # The bare run has no venv of its own: null means the sandbox's default.
        assert task["venv_id"] is None
        assert task["use_storage"] is False
        assert task["storage_allowed_paths"] == []
        assert task["storage_credentials"] is None
        assert "org_id" not in task["global_kwargs"]
        assert task["func_kwargs"] == {"x": 1}


def _plain_webhook_trigger_node(graph):
    python_code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
    return WebhookTriggerNode.objects.create(
        graph=graph, node_name="webhook_entry", python_code=python_code
    )


def _run_code_of(client, node, named_by):
    """Run the node's code, naming it by its target slot or by its PythonCode id."""
    if named_by == "target":
        target_type = "webhook_trigger_node" if isinstance(node, WebhookTriggerNode) else "python_node"
        return _run_target(client, target_type, node.id)
    return client.post(URL, {"python_code_id": node.python_code_id, "variables": {}}, format="json")


NAMED_BY = ["target", "python_code_id"]
EDITOR = Permission.READ | Permission.UPDATE


@pytest.mark.django_db
class TestTriggerNodeCodeNeedsRun:
    """A trigger node's code runs need flows:use on top of flows:update, however
    the request names the code."""

    @pytest.mark.parametrize("via_api_key", [False, True], ids=["session", "user-api-key"])
    @pytest.mark.parametrize(
        ("flows_permissions", "expected_status"),
        [
            pytest.param(EDITOR, 403, id="update-without-use"),
            pytest.param(Permission.READ | Permission.USE, 403, id="use-without-update"),
            pytest.param(EDITOR | Permission.USE, 200, id="update-and-use"),
        ],
    )
    @pytest.mark.parametrize("named_by", NAMED_BY)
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
        node = _plain_webhook_trigger_node(acme_graph)

        response = _run_code_of(client, node, named_by)

        assert response.status_code == expected_status, response.data
        if expected_status == 403:
            if named_by == "python_code_id" and flows_permissions == EDITOR:
                # Named by its code, the flow that holds it is asked: the role may
                # edit that flow and lacks Run on it.
                assert response.data["code"] == "entity_permission_denied"
                assert response.data["denied_entities"] == [
                    {
                        "entity_type": "flow",
                        "id": acme_graph.id,
                        "name": acme_graph.name,
                        "action": "use",
                    }
                ]
            else:
                assert response.data["code"] == "permission_denied"
            assert not sandbox_intake.bodies
            assert not PythonCodeResult.objects.exists()
        else:
            assert len(sandbox_intake.bodies) == 1
            assert PythonCodeResult.objects.get(
                execution_id=response.data["execution_id"]
            ).python_code_id == node.python_code_id

    @pytest.mark.parametrize("named_by", NAMED_BY)
    def test_python_node_code_needs_no_use(
        self, custom_role_client, acme, acme_graph, sandbox_intake, named_by
    ):
        client = custom_role_client(acme, {ResourceType.FLOWS: EDITOR}, "code-python")
        node = _python_node(acme_graph)

        response = _run_code_of(client, node, named_by)

        assert response.status_code == 200, response.data

    @pytest.mark.parametrize("named_by", NAMED_BY)
    def test_superadmin_needs_no_role(
        self, org_client_as, superadmin, acme, acme_graph, sandbox_intake, named_by
    ):
        node = _plain_webhook_trigger_node(acme_graph)

        response = _run_code_of(org_client_as(superadmin, acme), node, named_by)

        assert response.status_code == 200, response.data

    def test_trigger_target_without_use_is_denied_before_the_lookup(
        self, custom_role_client, acme, sandbox_intake
    ):
        """The slot type alone decides the USE gate, so the 403 says nothing about the id."""
        client = custom_role_client(acme, {ResourceType.FLOWS: EDITOR}, "code-no-use")

        response = _run_target(client, "webhook_trigger_node", 999_999)

        assert response.status_code == 403, response.data
        assert response.data["code"] == "permission_denied"

    def test_foreign_trigger_code_by_python_code_id_stays_not_found_without_use(
        self, custom_role_client, acme, beta_graph, sandbox_intake
    ):
        """By `python_code_id` the USE gate runs after the visibility check, so another
        org's trigger code is the endpoint's usual "does not exist", not the USE 403."""
        client = custom_role_client(acme, {ResourceType.FLOWS: EDITOR}, "code-id-xorg")
        node = _plain_webhook_trigger_node(beta_graph)

        response = _run_code_of(client, node, "python_code_id")

        assert response.status_code == 400, response.data
        assert "does not exist" in response.data["message"]
        assert not sandbox_intake.bodies
