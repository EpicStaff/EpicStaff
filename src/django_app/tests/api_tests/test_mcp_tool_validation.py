import pytest

from tables.models.mcp_models import McpTool
from tables.services.secrets import secret_service
from tests.error_envelope import details_by_attr
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

MCP_TOOLS_URL = "/api/mcp-tools/"


@pytest.fixture
def client(client_as, admin_acme, acme):
    api_client = client_as(admin_acme)
    api_client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return api_client


def _payload(**overrides):
    return {
        "name": "mcp-tool",
        "transport": "https://example.com/mcp",
        "tool_name": "search",
        **overrides,
    }


def _assert_invalid(response, field_name):
    assert response.status_code == 400, response.data
    assert response.data["type"] == "client_error"
    assert field_name in details_by_attr(response.data)


@pytest.mark.django_db
class TestMcpToolTransport:
    @pytest.mark.parametrize(
        "transport",
        [
            "/x.py",
            "file:///tmp/a.py",
            "ftp://example.com/mcp",
            "http://",
        ],
    )
    def test_non_http_transport_is_rejected(self, client, transport):
        _assert_invalid(client.post(MCP_TOOLS_URL, _payload(transport=transport), format="json"), "transport")
        assert not McpTool.objects.exists()

    @pytest.mark.parametrize(
        "transport",
        [
            "http://mcp-server:8000/sse",
            "http://[::1]:8000/sse",
        ],
    )
    def test_http_transport_is_accepted(self, client, transport):
        response = client.post(MCP_TOOLS_URL, _payload(transport=transport), format="json")

        assert response.status_code == 201, response.data
        assert response.data["transport"] == transport


@pytest.mark.django_db
class TestMcpToolTimeouts:
    @pytest.mark.parametrize(
        "field_name,minimum,maximum", [("timeout", 1, 1800), ("init_timeout", 1, 120)]
    )
    def test_bounds_are_inclusive(self, client, field_name, minimum, maximum):
        for value in (minimum, maximum):
            response = client.post(
                MCP_TOOLS_URL, _payload(name=f"tool-{value}", **{field_name: value}), format="json"
            )

            assert response.status_code == 201, response.data
            assert response.data[field_name] == value

    @pytest.mark.parametrize(
        "field_name,value",
        [
            ("timeout", 0),
            ("timeout", 1801),
            ("init_timeout", 121),
            ("timeout", "nan"),
        ],
    )
    def test_out_of_bounds_is_rejected(self, client, field_name, value):
        _assert_invalid(
            client.post(MCP_TOOLS_URL, _payload(**{field_name: value}), format="json"), field_name
        )


@pytest.mark.django_db
class TestMcpToolAuthSecret:
    def test_put_with_null_auth_secret_clears_it(self, client, acme):
        secret = secret_service.create(text="token", org=acme, name="MCP_TOKEN")
        tool = McpTool.objects.create(
            org=acme,
            name="with-secret",
            transport="https://example.com/mcp",
            tool_name="search",
            auth_secret=secret,
        )

        response = client.put(
            f"{MCP_TOOLS_URL}{tool.id}/",
            _payload(name="with-secret", auth_secret_id=None, timeout=30, init_timeout=10),
            format="json",
        )

        assert response.status_code == 200, response.data
        tool.refresh_from_db()
        assert tool.auth_secret_id is None
