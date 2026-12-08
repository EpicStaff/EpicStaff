"""The two HTTP surfaces.

An explicit APIClient is built here rather than using the shared auth_client
fixture: tests/settings.py clears DEFAULT_AUTHENTICATION_CLASSES, which makes that
fixture return 403 for everything. Pattern follows
tests/api_tests/test_secret_selection_cross_org.py.
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rbac.models import Organization, OrganizationUser, Role
from rbac.models.enums import BuiltInRole
from rest_framework.test import APIClient
from tables.models import McpTool, PythonCode
from ai_models.models import LLMConfig, LLMModel
from tables.models.graph_models import (
    ClassificationDecisionTableNode,
    Graph,
    PythonNode,
)
from tables.services.secrets import secret_service

DECLARING_CODE = 'def main(**kwargs):\n    return get_secret("USAGE_KEY")\n'


def _results(resp):
    """The rows out of a list response, paginated or not.

    Copied from tests/api_tests/test_secret_api.py:91 — the project's pagination
    is LimitOffsetPagination with a PAGE_SIZE of 500000, and this endpoint's shape
    should not be assumed either way by a test that is about usage counts.
    """
    body = resp.data
    return body["results"] if isinstance(body, dict) and "results" in body else body


@pytest.fixture
def org(db):
    return Organization.objects.create(name="Org SecretUsageApi")


@pytest.fixture
def other_org(db):
    return Organization.objects.create(name="Org SecretUsageApi Other")


def _client(*, django_user_model, org, role_name, email):
    role = Role.objects.get(name=role_name, is_built_in=True, org__isnull=True)
    user = django_user_model.objects.create_user(email=email, password="StrongPass123!")
    OrganizationUser.objects.create(user=user, org=org, role=role)
    client = APIClient()
    client.force_authenticate(user=user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
    return client


@pytest.fixture
def admin_client(db, django_user_model, org):
    return _client(
        django_user_model=django_user_model,
        org=org,
        role_name=BuiltInRole.ORG_ADMIN,
        email="usage_admin@example.com",
    )


@pytest.fixture
def secret(org):
    return secret_service.create(text="sk-api", org=org, name="USAGE_KEY")


@pytest.fixture
def used_secret(org, secret):
    """The secret declared by a flow node, and referenced by a tool and an LLM config."""
    graph = Graph.objects.create(name="API flow", org=org)
    python_code = PythonCode.objects.create(code=DECLARING_CODE)
    # Usage means declared: a node that only names the secret is not a user of it.
    python_code.secrets.set([secret])
    PythonNode.objects.create(
        graph=graph, node_name="charge_card", python_code=python_code
    )
    McpTool.objects.create(
        name="api tool",
        transport="https://example.com/sse",
        tool_name="search",
        org=org,
        auth_secret=secret,
    )
    LLMConfig.objects.create(
        custom_name="api cfg",
        model=LLMModel.objects.create(name="gpt-4o-api", llm_provider=None, org=org),
        org=org,
        api_key_secret=secret,
    )
    return secret


def _unions(captured):
    return [
        query for query in captured.captured_queries if "UNION" in query["sql"].upper()
    ]


@pytest.mark.django_db
class TestUsageCount:
    """usage_count is one union per request, never one per secret: a per-row sweep
    made the secrets page cost grow with the organisation."""

    def test_list_reports_counts_with_one_usage_sweep(self, admin_client, org, used_secret):
        for index in range(5):
            secret_service.create(text=f"sk-once{index}", org=org, name=f"ONCE_{index}")

        with CaptureQueriesContext(connection) as captured:
            resp = admin_client.get("/api/secrets/")

        assert resp.status_code == 200, resp.content
        rows = _results(resp)
        assert len(rows) == 6
        row = next(item for item in rows if item["id"] == used_secret.pk)
        assert row["usage_count"] == {"readable": 3, "hidden": 0}
        assert len(_unions(captured)) == 1

    def test_retrieve_reports_counts_with_one_usage_sweep(self, admin_client, org, used_secret):
        for index in range(5):
            secret_service.create(text=f"sk-r{index}", org=org, name=f"R_KEY_{index}")

        with CaptureQueriesContext(connection) as captured:
            resp = admin_client.get(f"/api/secrets/{used_secret.pk}/")

        assert resp.status_code == 200, resp.content
        assert resp.data["usage_count"] == {"readable": 3, "hidden": 0}
        assert len(_unions(captured)) == 1


@pytest.mark.django_db
class TestUsageDetailEndpoint:
    def test_a_decision_table_reports_pre_and_post_as_separate_blocks(
        self, admin_client, org, secret
    ):
        """What the Secret Usage page needs to say *where* the secret is used: one
        node, two independent declarations, each named by its code block."""
        graph = Graph.objects.create(name="CDT flow", org=org)
        pre_code = PythonCode.objects.create(code=DECLARING_CODE)
        pre_code.secrets.set([secret])
        post_code = PythonCode.objects.create(code=DECLARING_CODE)
        post_code.secrets.set([secret])
        ClassificationDecisionTableNode.objects.create(
            graph=graph,
            node_name="classify",
            pre_python_code=pre_code,
            post_python_code=post_code,
        )

        resp = admin_client.get(f"/api/secrets/{secret.pk}/usage/")

        assert resp.status_code == 200, resp.content
        nodes = resp.data["categories"][0]["items"][0]["nodes"]
        assert [node["code_field"] for node in nodes] == [
            "post_python_code",
            "pre_python_code",
        ]
        assert {node["name"] for node in nodes} == {"classify"}
        assert len({node["id"] for node in nodes}) == 1
        # One flow to lose, so the count the list endpoint shows is unchanged.
        assert resp.data["readable_total"] == 1

    def test_same_named_nodes_in_one_flow_are_listed_by_id(
        self, admin_client, org, secret
    ):
        """The client tells nodes apart by `id` and labels them by `node_number`,
        because two nodes in one flow may share a name."""
        graph = Graph.objects.create(name="Twin flow", org=org)
        twins = []
        for _ in range(2):
            python_code = PythonCode.objects.create(code=DECLARING_CODE)
            python_code.secrets.set([secret])
            twins.append(
                PythonNode.objects.create(
                    graph=graph, node_name="charge", python_code=python_code
                )
            )

        resp = admin_client.get(f"/api/secrets/{secret.pk}/usage/")

        assert resp.status_code == 200, resp.content
        nodes = resp.data["categories"][0]["items"][0]["nodes"]
        assert [(node["id"], node["node_number"]) for node in nodes] == [
            (twins[0].pk, twins[0].node_number),
            (twins[1].pk, twins[1].node_number),
        ]
        assert resp.data["readable_total"] == 1

    def test_payload_shape_across_all_three_categories(self, admin_client, used_secret):
        resp = admin_client.get(f"/api/secrets/{used_secret.pk}/usage/")

        assert resp.status_code == 200, resp.content
        assert resp.data["readable_total"] == 3
        assert resp.data["hidden_total"] == 0
        assert [category["key"] for category in resp.data["categories"]] == [
            "flows",
            "tools",
            "llm_configs",
        ]

        flows = resp.data["categories"][0]["items"]
        assert len(flows) == 1
        assert flows[0]["name"] == "API flow"
        node = PythonNode.objects.get(graph_id=flows[0]["id"])
        assert flows[0]["nodes"] == [
            {
                "id": node.pk,
                "node_number": node.node_number,
                "name": "charge_card",
                "node_type": "python",
                "code_field": "python_code",
            }
        ]

        assert resp.data["categories"][1]["items"] == [
            {"name": "api tool", "type": "mcp_tool"}
        ]
        assert resp.data["categories"][2]["items"] == [
            {"name": "api cfg", "type": "llm_config"}
        ]

    def test_another_orgs_secret_is_404_not_403(self, admin_client, other_org):
        """403 would confirm the row exists. Queryset scoping must make it a 404."""
        foreign = secret_service.create(
            text="sk-foreign", org=other_org, name="FOREIGN_KEY"
        )

        resp = admin_client.get(f"/api/secrets/{foreign.pk}/usage/")

        assert resp.status_code == 404, resp.content

    @pytest.mark.parametrize("role_name", [BuiltInRole.VIEWER, BuiltInRole.MEMBER])
    def test_roles_without_secrets_read_are_denied(
        self, django_user_model, org, secret, role_name
    ):
        """The seeded viewer bitmask is USE|LIST with no READ bit, and usage is
        mapped to READ — so the whole Secrets surface stays Org-Admin-only."""
        client = _client(
            django_user_model=django_user_model,
            org=org,
            role_name=role_name,
            email=f"usage_{role_name}@example.com".lower(),
        )

        resp = client.get(f"/api/secrets/{secret.pk}/usage/")

        assert resp.status_code == 403, resp.content
