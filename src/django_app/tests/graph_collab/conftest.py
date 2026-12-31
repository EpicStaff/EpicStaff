import importlib.util
import unittest.mock

import fakeredis
import pytest

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.urls import re_path
from asgiref.testing import ApplicationCommunicator
from channels.routing import URLRouter
from channels.testing import WebsocketCommunicator

from rbac.models import OrganizationUser
from tables.models import Graph
from tables.graph_collab import consumers
from tables.graph_collab.consumers import GraphEditConsumer
from tables.graph_collab.presence_service import GraphPresenceService
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


application = URLRouter(
    [re_path(r"ws/graphs/(?P<graph_id>\d+)/edit/$", GraphEditConsumer.as_asgi())]
)


class GraphEditCommunicator(WebsocketCommunicator):
    """A communicator under which database calls give their connection back, as in production.

    The one of channels turns that off to protect a test's transaction. The socket tests use
    no such transaction, and presence reads the database on a new thread in every test: each
    would keep one connection, until the pool is empty and an unrelated test waits for it.
    """

    send_input = ApplicationCommunicator.send_input
    receive_output = ApplicationCommunicator.receive_output


CHANNEL_LAYERS_OVERRIDE = {
    "default": {
        "BACKEND": "channels.layers.InMemoryChannelLayer",
    }
}


@pytest.fixture(autouse=True)
def channel_layer_settings():
    """Override channel layers so each test gets a fresh in-memory layer."""
    with override_settings(CHANNEL_LAYERS=CHANNEL_LAYERS_OVERRIDE):
        yield


@pytest.fixture
def test_graph(db, default_org):
    return Graph.objects.create(name="test-graph-collab", org=default_org)


@pytest.fixture
def test_user(db, default_org, role_viewer):
    """A Viewer of the graph's org: FLOWS READ is all co-editing requires to connect."""
    User = get_user_model()
    user = User.objects.create_user(
        email="collab@example.com",
        password="TestPass123!",
        display_name="Collab User",
    )
    OrganizationUser.objects.create(user=user, org=default_org, role=role_viewer)
    return user


@pytest.fixture
def second_user(db, default_org, role_viewer):
    User = get_user_model()
    user = User.objects.create_user(
        email="collab2@example.com",
        password="TestPass123!",
        display_name="Second User",
    )
    OrganizationUser.objects.create(user=user, org=default_org, role=role_viewer)
    return user


@pytest.fixture
def fake_redis():
    fake = fakeredis.FakeStrictRedis()
    with unittest.mock.patch(
        "rbac.identity.tickets.get_redis_connection",
        return_value=fake,
    ):
        yield fake


@pytest.fixture
def presence_redis_server():
    """The Redis every worker keeps presence in; `connected = False` makes it unreachable."""
    return fakeredis.FakeServer()


@pytest.fixture(autouse=True)
def presence_redis(presence_redis_server):
    fake = fakeredis.FakeStrictRedis(server=presence_redis_server)
    with unittest.mock.patch(
        "tables.graph_collab.presence_service.get_redis_connection",
        return_value=fake,
    ):
        yield fake


@pytest.fixture
def auth_client(api_client, regular_user, default_org):
    """
    Override the global auth_client for graph_collab tests.
    GraphViewSet does not declare authentication_classes, so it inherits the
    empty DEFAULT_AUTHENTICATION_CLASSES from test settings — meaning
    credentials() headers are never processed and request.user stays
    AnonymousUser. force_authenticate bypasses the auth middleware entirely
    and sets request.user directly, which is what these tests need.

    Org-scoped endpoints still resolve the active organization from the
    X-Organization-Id header (regardless of authentication_classes), so it
    must be set here too — regular_user is an Org Admin member of
    default_org, the same org the shared graph/agent fixtures use.
    """
    api_client.force_authenticate(user=regular_user)
    api_client.credentials(HTTP_X_ORGANIZATION_ID=str(default_org.id))
    return api_client


@pytest.fixture
def make_communicator():
    from django.contrib.auth.models import AnonymousUser

    def _make(graph_id: int, user=None):
        communicator = GraphEditCommunicator(application, f"ws/graphs/{graph_id}/edit/")
        communicator.scope["user"] = user or AnonymousUser()
        return communicator

    return _make


@pytest.fixture
def make_worker():
    """Start one more Django worker; returns its counterpart of `make_communicator`.

    The worker runs its own copy of the consumer module with its own presence service, so it
    shares with the other workers only what they share in production: Redis, the channel
    layer and the database.
    """

    def _make_worker(presence_service=None, presence_heartbeat_interval=None):
        spec = importlib.util.spec_from_file_location("worker_consumers", consumers.__file__)
        worker_consumers = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(worker_consumers)
        worker_consumers.presence_service = presence_service or GraphPresenceService()
        consumer_class = worker_consumers.GraphEditConsumer
        if presence_heartbeat_interval is not None:
            consumer_class.presence_heartbeat_interval = presence_heartbeat_interval
        worker_application = URLRouter(
            [re_path(r"ws/graphs/(?P<graph_id>\d+)/edit/$", consumer_class.as_asgi())]
        )

        def _make(graph_id: int, user):
            communicator = GraphEditCommunicator(
                worker_application, f"ws/graphs/{graph_id}/edit/"
            )
            communicator.scope["user"] = user
            return communicator

        return _make

    return _make_worker
