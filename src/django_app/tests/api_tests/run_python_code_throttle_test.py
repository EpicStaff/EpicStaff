"""POST /api/run-python-code/ is rate limited per user: every run it accepts is a
sandbox execution, so one caller must not be able to start them as fast as it can
send requests. Both request forms (`python_code_id` and `target`) and every way the
same user authenticates (JWT, personal API key) draw on one bucket.

Real view, service and RBAC; the sandbox is the recording intake (`sandbox_intake`),
so a started run is a submission the intake received."""

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from rest_framework import status
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from rbac.models import OrganizationUser
from tables.models import Graph, PythonCode, PythonNode
from tools.models import PythonCodeTool
from utils.throttling import FixedWindowRateThrottle

pytestmark = pytest.mark.usefixtures("pin_throttle_clock")

URL = "/api/run-python-code/"
SCOPE = "run_python_code"


@pytest.fixture(autouse=True)
def run_python_code_rate(monkeypatch):
    """Two runs a minute for this scope, starting from an empty bucket.

    Throttle classes read their rate table once, at class definition, so the table the
    fixed-window throttles share is replaced for the test; every other scope keeps its
    configured rate. The counters live in the real cache, so this scope's are cleared."""
    monkeypatch.setattr(
        FixedWindowRateThrottle,
        "THROTTLE_RATES",
        {**FixedWindowRateThrottle.THROTTLE_RATES, SCOPE: "2/min"},
    )
    cache.delete_pattern(f"throttle_{SCOPE}_*")
    yield
    cache.delete_pattern(f"throttle_{SCOPE}_*")


@pytest.fixture
def tool_code(default_org):
    """Code the active org can run by id: it backs one of the org's own tools."""
    python_code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
    PythonCodeTool.objects.create(
        name="throttled-tool",
        description="",
        python_code=python_code,
        built_in=False,
        org=default_org,
    )
    return python_code


@pytest.fixture
def python_node(default_org, org_storage):
    org_storage(default_org)
    graph = Graph.objects.create(name="throttled-graph", org=default_org)
    python_code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
    return PythonNode.objects.create(graph=graph, python_code=python_code)


@pytest.fixture
def api_key_client(user_api_key, default_org):
    """The same user as `auth_client`, authenticated with a personal API key."""
    raw_key, _ = user_api_key
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=raw_key, HTTP_X_ORGANIZATION_ID=str(default_org.id))
    return client


@pytest.fixture
def other_user_client(default_org, org_admin_role):
    """Another Org Admin of the same org, with its own JWT."""
    user = get_user_model().objects.create_user(
        email="other-runner@example.com", password="OtherStrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=default_org, role=org_admin_role)
    client = APIClient()
    client.credentials(
        HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(user).access_token}",
        HTTP_X_ORGANIZATION_ID=str(default_org.id),
    )
    return client


def _run_code(client, python_code):
    return client.post(URL, {"python_code_id": python_code.id, "variables": {}}, format="json")


def _run_target(client, node):
    return client.post(
        URL, {"target": {"type": "python_node", "id": node.id}, "variables": {}}, format="json"
    )


@pytest.mark.django_db
def test_requests_beyond_rate_get_429_and_start_no_run(auth_client, tool_code, sandbox_intake):
    statuses = [_run_code(auth_client, tool_code).status_code for _ in range(2)]

    response = _run_code(auth_client, tool_code)

    assert statuses == [200, 200]
    assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
    # THROTTLE_CLOCK sits 30 s into its minute.
    assert response["Retry-After"] == "30"
    assert len(sandbox_intake.bodies) == 2


@pytest.mark.django_db
@pytest.mark.parametrize("third_request", ["python_code_id", "target"])
def test_target_form_shares_the_same_bucket(
    auth_client, tool_code, python_node, sandbox_intake, third_request
):
    assert _run_code(auth_client, tool_code).status_code == 200
    assert _run_target(auth_client, python_node).status_code == 200

    if third_request == "python_code_id":
        response = _run_code(auth_client, tool_code)
    else:
        response = _run_target(auth_client, python_node)

    assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
    assert len(sandbox_intake.bodies) == 2


@pytest.mark.django_db
def test_bucket_is_per_user(auth_client, other_user_client, tool_code, sandbox_intake):
    for _ in range(2):
        _run_code(auth_client, tool_code)
    assert _run_code(auth_client, tool_code).status_code == status.HTTP_429_TOO_MANY_REQUESTS

    response = _run_code(other_user_client, tool_code)

    assert response.status_code == status.HTTP_200_OK, response.data
    assert len(sandbox_intake.bodies) == 3


@pytest.mark.django_db
def test_personal_api_key_shares_owner_bucket(
    auth_client, api_key_client, tool_code, sandbox_intake
):
    assert _run_code(auth_client, tool_code).status_code == 200
    assert _run_code(api_key_client, tool_code).status_code == 200

    assert _run_code(api_key_client, tool_code).status_code == status.HTTP_429_TOO_MANY_REQUESTS
    assert _run_code(auth_client, tool_code).status_code == status.HTTP_429_TOO_MANY_REQUESTS
    assert len(sandbox_intake.bodies) == 2
