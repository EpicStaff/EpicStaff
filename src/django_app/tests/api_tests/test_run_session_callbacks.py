import pytest
from django.test import override_settings
from django.urls import reverse
from rest_framework import status

from tables.models import Edge, EndNode, Session, SessionCallback, StartNode
from tests.error_envelope import details_by_attr
from tests.fixtures import *

SECRET = "x" * 32
ALLOWED = ["chat"]


@pytest.fixture
def session_data(graph):
    """A graph the start node leads out of; the shared fixture's lone start node is not runnable."""
    start = StartNode.objects.create(graph=graph, variables={})
    end = EndNode.objects.create(graph=graph, output_map={})
    Edge.objects.create(graph=graph, start_node_id=start.pk, end_node_id=end.pk)
    return {"graph_id": graph.pk, "variables": {}}


def _system_client(api_client, env_api_key, default_org):
    raw_key, _ = env_api_key
    api_client.credentials(HTTP_X_API_KEY=raw_key, HTTP_X_ORGANIZATION_ID=str(default_org.id))
    return api_client


@pytest.mark.django_db
@override_settings(SESSION_CALLBACK_ALLOWED_HOSTS=ALLOWED)
def test_system_key_registers_callback(api_client, env_api_key, default_org, redis_client_mock, session_data):
    client = _system_client(api_client, env_api_key, default_org)
    payload = {**session_data, "callback_url": "http://chat:8000/chat/internal/v1/session-callbacks", "callback_secret": SECRET}

    response = client.post(reverse("run-session"), payload, format="json")

    assert response.status_code == status.HTTP_201_CREATED, response.content
    callback = SessionCallback.objects.get(session_id=response.data["session_id"])
    assert callback.url == payload["callback_url"]
    assert callback.encrypted_secret
    assert SECRET not in callback.encrypted_secret
    assert callback.status == SessionCallback.Status.REGISTERED


@pytest.fixture
def superadmin_user_key_client(api_client, superadmin_user, issue_api_key, default_org):
    raw_key, _ = issue_api_key(user=superadmin_user, name="superadmin-user-key")
    api_client.credentials(HTTP_X_API_KEY=raw_key, HTTP_X_ORGANIZATION_ID=str(default_org.id))
    return api_client


@pytest.fixture
def user_key_client(api_client, user_api_key, default_org):
    raw_key, _ = user_api_key
    api_client.credentials(HTTP_X_API_KEY=raw_key, HTTP_X_ORGANIZATION_ID=str(default_org.id))
    return api_client


@pytest.mark.django_db
@override_settings(SESSION_CALLBACK_ALLOWED_HOSTS=ALLOWED)
@pytest.mark.parametrize("caller", ["auth_client", "user_key_client", "superadmin_user_key_client"])
def test_only_the_system_key_can_register_a_callback(request, caller, redis_client_mock, session_data):
    client = request.getfixturevalue(caller)
    payload = {**session_data, "callback_url": "http://chat:8000/cb", "callback_secret": SECRET}

    response = client.post(reverse("run-session"), payload, format="json")

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert Session.objects.count() == 0


@pytest.mark.django_db
@override_settings(SESSION_CALLBACK_ALLOWED_HOSTS=ALLOWED)
@pytest.mark.parametrize(
    "url",
    [
        "http://evil.example/cb",
        "http://chat@evil.example/cb",
        "http://127.0.0.1:8000/cb",
        "ftp://chat/cb",
        "http://chat:abc/cb",
    ],
)
def test_host_not_on_allowlist_is_refused(api_client, env_api_key, default_org, redis_client_mock, session_data, url):
    client = _system_client(api_client, env_api_key, default_org)
    payload = {**session_data, "callback_url": url, "callback_secret": SECRET}

    response = client.post(reverse("run-session"), payload, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert "callback_url" in details_by_attr(response.data)
    assert Session.objects.count() == 0


@pytest.mark.django_db
@override_settings(SESSION_CALLBACK_ALLOWED_HOSTS=ALLOWED)
def test_allowed_host_with_port_is_accepted(api_client, env_api_key, default_org, redis_client_mock, session_data):
    client = _system_client(api_client, env_api_key, default_org)
    payload = {**session_data, "callback_url": "http://chat:8080/cb", "callback_secret": SECRET}

    response = client.post(reverse("run-session"), payload, format="json")

    assert response.status_code == status.HTTP_201_CREATED, response.content


@pytest.mark.django_db
@override_settings(SESSION_CALLBACK_ALLOWED_HOSTS=ALLOWED)
@pytest.mark.parametrize(
    "callback_secret", [{"callback_secret": "short"}, {}], ids=["short-secret", "no-secret"]
)
def test_a_callback_without_a_strong_secret_is_refused(
    api_client, env_api_key, default_org, redis_client_mock, session_data, callback_secret
):
    client = _system_client(api_client, env_api_key, default_org)
    payload = {**session_data, "callback_url": "http://chat:8000/cb", **callback_secret}

    response = client.post(reverse("run-session"), payload, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert Session.objects.count() == 0


@pytest.mark.django_db
@override_settings(SESSION_CALLBACK_ALLOWED_HOSTS=ALLOWED)
def test_unreceived_publish_enqueues_error_callback(
    api_client,
    env_api_key,
    default_org,
    redis_client_mock,
    session_data,
    django_capture_on_commit_callbacks,
):
    redis_client_mock.publish.return_value = 0  # no crew instance received the session
    client = _system_client(api_client, env_api_key, default_org)
    payload = {**session_data, "callback_url": "http://chat/cb", "callback_secret": SECRET}

    with django_capture_on_commit_callbacks(execute=True):
        response = client.post(reverse("run-session"), payload, format="json")

    assert response.status_code == status.HTTP_201_CREATED, response.content
    callback = SessionCallback.objects.get(session_id=response.data["session_id"])
    assert callback.status == SessionCallback.Status.PENDING
    assert callback.payload["status"] == "error"
