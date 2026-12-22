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
from tables.models import PythonCode
from ai_models.models import EmbeddingConfig, EmbeddingModel, LLMConfig, LLMModel
from tables.models.graph_models import (
    ClassificationDecisionTableNode,
    Graph,
    PythonNode,
)
from tables.services.secrets import secret_service, secret_usage_service
from tools.models import McpTool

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

    def test_list_query_count_does_not_grow_with_marker_usage(self, admin_client, org):
        """Markers are matched by name in Python, so a per-secret or per-config query
        would slip in unnoticed; the list must cost the same for 1 or 5 of each."""

        def add_secret_used_by_marker(index):
            secret_service.create(text=f"sk-m{index}", org=org, name=f"MARKER_KEY_{index}")
            _marker_config(
                org=org,
                name=f"marker cfg {index}",
                extra_headers={"X-Auth": f"Bearer epicstaff_secret(MARKER_KEY_{index})"},
            )

        def list_queries():
            with CaptureQueriesContext(connection) as captured:
                resp = admin_client.get("/api/secrets/")
            assert resp.status_code == 200, resp.content
            assert all(
                row["usage_count"] == {"readable": 1, "hidden": 0} for row in _results(resp)
            )
            return len(captured.captured_queries)

        add_secret_used_by_marker(0)
        admin_client.get("/api/secrets/")  # warm per-request caches out of the measurement
        with_one = list_queries()
        for index in range(1, 5):
            add_secret_used_by_marker(index)

        assert list_queries() == with_one

    def test_retrieve_reports_counts_with_one_usage_sweep(self, admin_client, org, used_secret):
        for index in range(5):
            secret_service.create(text=f"sk-r{index}", org=org, name=f"R_KEY_{index}")

        with CaptureQueriesContext(connection) as captured:
            resp = admin_client.get(f"/api/secrets/{used_secret.pk}/")

        assert resp.status_code == 200, resp.content
        assert resp.data["usage_count"] == {"readable": 3, "hidden": 0}
        assert len(_unions(captured)) == 1


def _marker_config(*, org, model_class=LLMConfig, name="marker cfg", **fields):
    """An LLM or embedding config in `org` with the given fields."""
    if model_class is LLMConfig:
        model = LLMModel.objects.create(name=f"model {name}", llm_provider=None, org=org)
    else:
        model = EmbeddingModel.objects.create(name=f"model {name}", org=org)
    return model_class.objects.create(custom_name=name, model=model, org=org, **fields)


#: A header value naming the `secret` fixture by marker.
MARKER = "Bearer epicstaff_secret(USAGE_KEY)"


def _list_count(client, secret_id):
    rows = _results(client.get("/api/secrets/"))
    return next(row for row in rows if row["id"] == secret_id)["usage_count"]


@pytest.mark.django_db
class TestMarkerUsage:
    """A config naming the secret in an `epicstaff_secret(<name>)` marker uses it: a run
    resolves the marker, so deleting the secret would break the config. The list count
    and the detail must say so, and agree."""

    @pytest.mark.parametrize(
        "model_class, field, expected_type",
        [
            (LLMConfig, "extra_headers", "llm_config"),
            (LLMConfig, "connection", "llm_config"),
            (EmbeddingConfig, "extra_headers", "embedding_config"),
            (EmbeddingConfig, "connection", "embedding_config"),
        ],
    )
    def test_a_marker_in_a_config_field_is_usage(
        self, admin_client, org, secret, model_class, field, expected_type
    ):
        config = _marker_config(
            org=org, model_class=model_class, **{field: {"X-Auth": MARKER}}
        )

        resp = admin_client.get(f"/api/secrets/{secret.pk}/usage/")

        assert resp.status_code == 200, resp.content
        assert resp.data["categories"] == [
            {
                "key": "llm_configs",
                "items": [{"id": config.pk, "name": "marker cfg", "type": expected_type}],
            }
        ]
        assert (resp.data["readable_total"], resp.data["hidden_total"]) == (1, 0)
        assert _list_count(admin_client, secret.pk) == {"readable": 1, "hidden": 0}

    @pytest.mark.parametrize(
        "by_api_key, marker_fields",
        [
            (True, ("extra_headers",)),
            (False, ("extra_headers", "connection")),
            (True, ("extra_headers", "connection")),
        ],
        ids=["api-key-and-header", "header-and-connection", "api-key-and-both"],
    )
    def test_a_config_using_the_secret_several_ways_is_one_usage(
        self, admin_client, org, secret, by_api_key, marker_fields
    ):
        config = _marker_config(
            org=org,
            api_key_secret=secret if by_api_key else None,
            **{field: {"X-Auth": MARKER} for field in marker_fields},
        )

        resp = admin_client.get(f"/api/secrets/{secret.pk}/usage/")

        assert resp.status_code == 200, resp.content
        assert resp.data["categories"] == [
            {
                "key": "llm_configs",
                "items": [{"id": config.pk, "name": "marker cfg", "type": "llm_config"}],
            }
        ]
        assert resp.data["readable_total"] == 1
        assert _list_count(admin_client, secret.pk) == {"readable": 1, "hidden": 0}

    def test_a_marker_in_another_org_does_not_use_a_namesake(
        self, admin_client, org, other_org, secret
    ):
        """A marker binds by name inside its own organization only."""
        foreign = secret_service.create(text="sk-foreign", org=other_org, name="USAGE_KEY")
        _marker_config(org=other_org, name="foreign cfg", extra_headers={"X-Auth": MARKER})

        resp = admin_client.get(f"/api/secrets/{secret.pk}/usage/")

        assert resp.status_code == 200, resp.content
        assert resp.data["categories"] == []
        assert (resp.data["readable_total"], resp.data["hidden_total"]) == (0, 0)
        assert _list_count(admin_client, secret.pk) == {"readable": 0, "hidden": 0}
        # The foreign config does use the secret of its own organization.
        assert secret_usage_service.totals(
            org_id=other_org.id, secret_ids={foreign.pk}
        ) == {foreign.pk: 1}

    @pytest.mark.parametrize(
        "bad_headers",
        [
            {"X-Auth": "Bearer epicstaff_secret(MISSING_KEY)"},
            ["epicstaff_secret(USAGE_KEY)"],
            "epicstaff_secret(USAGE_KEY)",
            # The resolver reads markers from values only, never from keys.
            {"epicstaff_secret(USAGE_KEY)": "value"},
            {"X-Auth": "epicstaff_secret( )"},
        ],
        ids=["unknown-name", "json-list", "json-string", "marker-in-key", "empty-marker"],
    )
    def test_a_config_without_a_valid_marker_is_not_usage_and_does_not_fail(
        self, admin_client, org, secret, bad_headers
    ):
        """Rows stored before header validation may hold any JSON; the sweep must skip
        them and still count the valid marker next to them."""
        _marker_config(org=org, name="bad cfg", extra_headers=bad_headers)
        good = _marker_config(org=org, name="good cfg", extra_headers={"X-Auth": MARKER})

        resp = admin_client.get(f"/api/secrets/{secret.pk}/usage/")

        assert resp.status_code == 200, resp.content
        assert resp.data["categories"] == [
            {
                "key": "llm_configs",
                "items": [{"id": good.pk, "name": "good cfg", "type": "llm_config"}],
            }
        ]
        assert _list_count(admin_client, secret.pk) == {"readable": 1, "hidden": 0}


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
            {"id": McpTool.objects.get(name="api tool").pk, "name": "api tool", "type": "mcp_tool"}
        ]
        assert resp.data["categories"][2]["items"] == [
            {"id": LLMConfig.objects.get(custom_name="api cfg").pk, "name": "api cfg", "type": "llm_config"}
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
