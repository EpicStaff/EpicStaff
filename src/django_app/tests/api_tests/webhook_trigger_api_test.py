import itertools
import uuid
from unittest import mock

import pytest
from django.urls import reverse

from tables.models.graph_models import Graph, TelegramTriggerNode, WebhookTriggerNode
from rbac.models import Organization, OrganizationUser, Role, RolePermission
from rbac.models.enums import BuiltInRole
from tables.models.webhook_models import (
    DirectWebhookConfig,
    NgrokWebhookConfig,
    ProviderType,
    WebhookTrigger,
    WebhookTriggerAuth,
    WebhookTriggerAuthKind,
)
from tables.models import PythonCode
from tables.services.secrets import secret_service
from tables.services.webhook_trigger_service import WebhookTriggerService
from rest_framework.test import APIClient
from tests.error_envelope import error_text

# `NgrokWebhookConfig.auth_token` is now a Secret reference
# (`auth_token_secret`) rather than a plaintext CharField — every place this
# module used to pass `auth_token="..."` directly now creates a Secret first
# via `secret_service.create(...)` and references it by id, mirroring the
# fixture pattern already established for Telegram in
# `telegram_trigger_node_api_test.py`.
_secret_name_counter = itertools.count(1)


def _make_secret(org, text):
    return secret_service.create(
        text=text, org=org, name=f"webhook-test-secret-{next(_secret_name_counter)}"
    )


@pytest.fixture
def other_org(db):
    return Organization.objects.create(name="Other Organization")


@pytest.fixture
def other_org_client(other_org, django_user_model):
    """A Member of `other_org` — used to prove cross-org invisibility/rejection."""
    role_member = Role.objects.get(
        name=BuiltInRole.MEMBER, is_built_in=True, org__isnull=True
    )
    user = django_user_model.objects.create_user(
        email="other-org-member@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=other_org, role=role_member)
    client = APIClient()
    client.force_authenticate(user=user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(other_org.id))
    return client


@pytest.mark.django_db
class TestWebhookTriggerAndNodeAPI:
    def test_create_webhook_trigger(self, auth_client, default_org):
        """
        Basic smoke test for /api/webhook-triggers/ create endpoint.
        Creates a trigger with no provider (provider_type=None), lands in the
        caller's active org.
        """
        url = reverse("webhooktrigger-list")
        payload = {
            "path": "myWebhook123",
            "provider_type": None,
        }

        response = auth_client.post(url, payload, format="json")

        assert response.status_code == 201
        assert WebhookTrigger.objects.count() == 1
        trigger = WebhookTrigger.objects.first()
        assert trigger.path == "myWebhook123"
        assert trigger.provider_type is None
        assert trigger.org_id == default_org.id

    def test_create_webhook_trigger_node_with_nested_trigger(
        self, auth_client, graph: Graph, default_org
    ):
        """
        Inline trigger creation from a node was removed —
        /api/webhook-trigger-nodes/ only accepts an *existing* WebhookTrigger
        id. Create the trigger via /api/webhook-triggers/ first, then attach
        it to the node by id.
        """
        trigger_response = auth_client.post(
            reverse("webhooktrigger-list"),
            {"path": "myWebhookNested", "provider_type": None},
            format="json",
        )
        assert trigger_response.status_code == 201, trigger_response.json()
        trigger_id = trigger_response.json()["id"]

        url = reverse("webhooktriggernode-list")
        payload = {
            "node_name": "My Webhook Trigger",
            "graph": graph.id,
            "python_code": {
                "libraries": ["requests"],
                "code": "def handler(event, context):\n    return event",
                "entrypoint": "handler",
                "global_kwargs": {},
            },
            "webhook_trigger": trigger_id,
            "metadata": {},
        }

        response = auth_client.post(url, payload, format="json")

        assert response.status_code == 201, response.json()
        data = response.json()
        assert data["node_name"] == "My Webhook Trigger"
        assert data["webhook_trigger"] == trigger_id

        # WebhookTrigger should be created with no provider type, org-stamped
        trigger = WebhookTrigger.objects.get(path="myWebhookNested")
        assert trigger.provider_type is None
        assert trigger.org_id == default_org.id

    def test_create_webhook_trigger_node_without_trigger(
        self, auth_client, graph: Graph
    ):
        """
        `webhook_trigger` is optional (matches the nullable model FK) — a node
        may be created before any trigger is attached to it.
        """
        url = reverse("webhooktriggernode-list")
        payload = {
            "node_name": "No Trigger Yet",
            "graph": graph.id,
            "python_code": {
                "libraries": [],
                "code": "def handler(event, context):\n    return event",
                "entrypoint": "handler",
                "global_kwargs": {},
            },
            "metadata": {},
        }

        response = auth_client.post(url, payload, format="json")

        assert response.status_code == 201, response.json()
        data = response.json()
        assert data["webhook_trigger"] is None

    def test_create_webhook_trigger_node_with_ngrok_trigger(
        self, auth_client, graph: Graph, default_org
    ):
        """
        Create a WebhookTrigger with a nested ngrok config via
        /api/webhook-triggers/, then attach it to a node by id.
        """
        secret = _make_secret(default_org, "test-token-abc")
        trigger_response = auth_client.post(
            reverse("webhooktrigger-list"),
            {
                "path": "myNgrokWebhook",
                "provider_type": "ngrok",
                "ngrok_config": {
                    "name": "test-ngrok",
                    "auth_token_secret_id": secret.id,
                    "domain": None,
                },
            },
            format="json",
        )
        assert trigger_response.status_code == 201, trigger_response.json()
        trigger_id = trigger_response.json()["id"]

        url = reverse("webhooktriggernode-list")
        payload = {
            "node_name": "My Ngrok Webhook Trigger",
            "graph": graph.id,
            "python_code": {
                "libraries": [],
                "code": "def handler(event, context):\n    return event",
                "entrypoint": "handler",
                "global_kwargs": {},
            },
            "webhook_trigger": trigger_id,
            "metadata": {},
        }

        response = auth_client.post(url, payload, format="json")

        assert response.status_code == 201, response.json()
        data = response.json()
        assert data["node_name"] == "My Ngrok Webhook Trigger"
        assert data["webhook_trigger"] == trigger_id

        trigger = WebhookTrigger.objects.get(path="myNgrokWebhook")
        assert trigger.provider_type == ProviderType.NGROK
        assert NgrokWebhookConfig.objects.filter(trigger=trigger).exists()

    def test_create_webhook_trigger_node_with_direct_trigger(
        self, auth_client, graph: Graph
    ):
        """
        Create a direct WebhookTrigger via /api/webhook-triggers/, then
        attach it to a node by id.
        """
        trigger_response = auth_client.post(
            reverse("webhooktrigger-list"),
            {
                "path": "myDirectWebhook",
                "provider_type": "direct",
            },
            format="json",
        )
        assert trigger_response.status_code == 201, trigger_response.json()
        trigger_id = trigger_response.json()["id"]

        url = reverse("webhooktriggernode-list")
        payload = {
            "node_name": "My Direct Webhook Trigger",
            "graph": graph.id,
            "python_code": {
                "libraries": [],
                "code": "def handler(event, context):\n    return event",
                "entrypoint": "handler",
                "global_kwargs": {},
            },
            "webhook_trigger": trigger_id,
            "metadata": {},
        }

        response = auth_client.post(url, payload, format="json")

        assert response.status_code == 201, response.json()
        data = response.json()
        assert data["node_name"] == "My Direct Webhook Trigger"
        assert data["webhook_trigger"] == trigger_id

        trigger = WebhookTrigger.objects.get(path="myDirectWebhook")
        assert trigger.provider_type == ProviderType.DIRECT
        assert DirectWebhookConfig.objects.filter(trigger=trigger).exists()

    def test_get_webhook_trigger_node_expands_nested_trigger_info(
        self, auth_client, graph: Graph, default_org
    ):
        """
        GET on /api/webhook-trigger-nodes/{id}/ (and the list endpoint) must
        expand `webhook_trigger` to its full nested representation (path,
        provider_type, ngrok_config) instead of the bare id — the write side
        (POST/PATCH) still takes/returns a plain id.
        """
        secret = _make_secret(default_org, "super-secret-value")
        trigger_response = auth_client.post(
            reverse("webhooktrigger-list"),
            {
                "path": "myNgrokWebhookForGet",
                "provider_type": "ngrok",
                "ngrok_config": {
                    "name": "get-test-ngrok",
                    "auth_token_secret_id": secret.id,
                    "domain": None,
                },
            },
            format="json",
        )
        assert trigger_response.status_code == 201, trigger_response.json()
        trigger_id = trigger_response.json()["id"]

        create_response = auth_client.post(
            reverse("webhooktriggernode-list"),
            {
                "node_name": "Get Nested Trigger",
                "graph": graph.id,
                "python_code": {
                    "libraries": [],
                    "code": "def handler(event, context):\n    return event",
                    "entrypoint": "handler",
                    "global_kwargs": {},
                },
                "webhook_trigger": trigger_id,
                "metadata": {},
            },
            format="json",
        )
        assert create_response.status_code == 201, create_response.json()
        # Write side (POST response) still returns the plain id, unchanged.
        assert create_response.json()["webhook_trigger"] == trigger_id
        node_id = create_response.json()["id"]

        detail = auth_client.get(
            reverse("webhooktriggernode-detail", args=[node_id])
        )
        assert detail.status_code == 200, detail.json()
        wt = detail.json()["webhook_trigger"]
        assert wt is not None
        assert wt["id"] == trigger_id
        assert wt["path"] == "myNgrokWebhookForGet"
        assert wt["provider_type"] == "ngrok"
        assert wt["ngrok_config"]["name"] == "get-test-ngrok"
        # auth_token must stay write-only/masked on the nested read
        assert "auth_token" not in wt["ngrok_config"]

        listing = auth_client.get(reverse("webhooktriggernode-list"))
        assert listing.status_code == 200
        listed = next(
            row for row in listing.json()["results"] if row["id"] == node_id
        )
        assert listed["webhook_trigger"]["path"] == "myNgrokWebhookForGet"

    def test_get_webhook_trigger_node_with_no_trigger_returns_null(
        self, auth_client, graph: Graph
    ):
        create_response = auth_client.post(
            reverse("webhooktriggernode-list"),
            {
                "node_name": "No Trigger For Get",
                "graph": graph.id,
                "python_code": {
                    "libraries": [],
                    "code": "def handler(event, context):\n    return event",
                    "entrypoint": "handler",
                    "global_kwargs": {},
                },
                "metadata": {},
            },
            format="json",
        )
        assert create_response.status_code == 201, create_response.json()
        node_id = create_response.json()["id"]

        detail = auth_client.get(
            reverse("webhooktriggernode-detail", args=[node_id])
        )
        assert detail.status_code == 200
        assert detail.json()["webhook_trigger"] is None


@pytest.mark.django_db
class TestWebhookTriggerOrgIsolation:
    """WebhookTrigger is now a top-level org-owned resource."""

    def test_non_superadmin_can_crud_own_org_trigger(
        self, auth_client, graph: Graph, default_org
    ):
        create = auth_client.post(
            reverse("webhooktrigger-list"),
            {"path": "org-crud-path", "provider_type": None},
            format="json",
        )
        assert create.status_code == 201
        trigger_id = create.data["id"]

        # /api/webhook-triggers/ only lists/retrieves
        # triggers that are actually attached to a flow trigger node — attach
        # one here so the subsequent list/update calls resolve via
        # get_queryset() as expected for a real flow-owned trigger.
        node_response = auth_client.post(
            reverse("webhooktriggernode-list"),
            {
                "node_name": "Own org CRUD node",
                "graph": graph.id,
                "python_code": {
                    "libraries": [],
                    "code": "def handler(event, context):\n    return event",
                    "entrypoint": "handler",
                    "global_kwargs": {},
                },
                "webhook_trigger": trigger_id,
                "metadata": {},
            },
            format="json",
        )
        assert node_response.status_code == 201, node_response.json()

        listing = auth_client.get(reverse("webhooktrigger-list"))
        assert listing.status_code == 200
        ids = [row["id"] for row in listing.json()["results"]]
        assert trigger_id in ids

        update = auth_client.patch(
            reverse("webhooktrigger-detail", args=[trigger_id]),
            {"path": "org-crud-path-renamed"},
            format="json",
        )
        assert update.status_code == 200
        assert WebhookTrigger.objects.get(id=trigger_id).path == "org-crud-path-renamed"

    def test_another_orgs_trigger_is_invisible(
        self, auth_client, other_org_client, other_org
    ):
        other_trigger = WebhookTrigger.objects.create(
            path="other-org-only-path", provider_type=None, org=other_org
        )
        # /api/webhook-triggers/ only surfaces triggers
        # attached to a flow trigger node — attach one in other_org so the
        # "own org can see it" control below reflects a real flow-owned row.
        other_org_graph = Graph.objects.create(name="other-org-graph", org=other_org)
        node_response = other_org_client.post(
            reverse("webhooktriggernode-list"),
            {
                "node_name": "Other org node",
                "graph": other_org_graph.id,
                "python_code": {
                    "libraries": [],
                    "code": "def handler(event, context):\n    return event",
                    "entrypoint": "handler",
                    "global_kwargs": {},
                },
                "webhook_trigger": other_trigger.id,
                "metadata": {},
            },
            format="json",
        )
        assert node_response.status_code == 201, node_response.json()

        listing = auth_client.get(reverse("webhooktrigger-list"))
        assert listing.status_code == 200
        ids = [row["id"] for row in listing.json()["results"]]
        assert other_trigger.id not in ids

        detail = auth_client.get(
            reverse("webhooktrigger-detail", args=[other_trigger.id])
        )
        assert detail.status_code == 404

        # confirm the other org's own client *can* see it (control)
        own_detail = other_org_client.get(
            reverse("webhooktrigger-detail", args=[other_trigger.id])
        )
        assert own_detail.status_code == 200

    def test_two_orgs_can_each_create_a_trigger_with_the_same_path(
        self, auth_client, other_org_client, default_org, other_org
    ):
        """A path is unique per organization: every URL carries its trigger's own id."""
        own = auth_client.post(
            reverse("webhooktrigger-list"),
            {"path": "same-path-two-orgs", "provider_type": None},
            format="json",
        )
        other = other_org_client.post(
            reverse("webhooktrigger-list"),
            {"path": "same-path-two-orgs", "provider_type": None},
            format="json",
        )

        assert own.status_code == 201, own.json()
        assert other.status_code == 201, other.json()
        assert set(
            WebhookTrigger.objects.filter(path="same-path-two-orgs").values_list("org_id", flat=True)
        ) == {default_org.id, other_org.id}

    def test_creating_node_with_webhook_trigger_int_ref_to_other_org_is_rejected(
        self, auth_client, graph: Graph, other_org
    ):
        other_trigger = WebhookTrigger.objects.create(
            path="cross-org-int-ref", provider_type=None, org=other_org
        )

        response = auth_client.post(
            reverse("webhooktriggernode-list"),
            {
                "node_name": "Cross org int ref",
                "graph": graph.id,
                "python_code": {
                    "libraries": [],
                    "code": "def handler(event, context):\n    return event",
                    "entrypoint": "handler",
                    "global_kwargs": {},
                },
                "webhook_trigger": other_trigger.id,
                "metadata": {},
            },
            format="json",
        )
        assert response.status_code == 400

    def test_non_superadmin_can_set_ngrok_config_on_own_org_trigger(
        self, auth_client, default_org
    ):
        secret = _make_secret(default_org, "secret-token-value")
        response = auth_client.post(
            reverse("webhooktrigger-list"),
            {
                "path": "own-org-ngrok",
                "provider_type": "ngrok",
                "ngrok_config": {
                    "name": "own-org-ngrok-config",
                    "auth_token_secret_id": secret.id,
                    "domain": None,
                },
            },
            format="json",
        )
        assert response.status_code == 201, response.json()
        trigger = WebhookTrigger.objects.get(path="own-org-ngrok")
        assert NgrokWebhookConfig.objects.filter(trigger=trigger).exists()

    def test_auth_token_absent_from_get_response(
        self, auth_client, graph: Graph, default_org
    ):
        secret = _make_secret(default_org, "super-secret-value")
        create = auth_client.post(
            reverse("webhooktrigger-list"),
            {
                "path": "hide-auth-token",
                "provider_type": "ngrok",
                "ngrok_config": {
                    "name": "hide-token-config",
                    "auth_token_secret_id": secret.id,
                    "domain": None,
                },
            },
            format="json",
        )
        assert create.status_code == 201, create.json()
        trigger_id = create.json()["id"]

        # WebhookTriggerViewSet.get_queryset only surfaces triggers attached
        # to a flow trigger node — attach one so the detail lookup below
        # resolves for a real flow-owned trigger.
        node_response = auth_client.post(
            reverse("webhooktriggernode-list"),
            {
                "node_name": "Ngrok auth token hidden",
                "graph": graph.id,
                "python_code": {
                    "libraries": [],
                    "code": "def handler(event, context):\n    return event",
                    "entrypoint": "handler",
                    "global_kwargs": {},
                },
                "webhook_trigger": trigger_id,
                "metadata": {},
            },
            format="json",
        )
        assert node_response.status_code == 201, node_response.json()

        detail = auth_client.get(reverse("webhooktrigger-detail", args=[trigger_id]))
        assert detail.status_code == 200
        ngrok_config = detail.json()["ngrok_config"]
        assert "auth_token" not in ngrok_config


def _trigger_detail(trigger):
    return reverse("webhooktrigger-detail", args=[trigger.id])


def _ngrok_trigger(org, path):
    trigger = WebhookTrigger.objects.create(path=path, provider_type=ProviderType.NGROK, org=org)
    NgrokWebhookConfig.objects.create(trigger=trigger, name="ng", auth_token_secret=_make_secret(org, "old"))
    return trigger


def _direct_trigger(org, path):
    trigger = WebhookTrigger.objects.create(path=path, provider_type=ProviderType.DIRECT, org=org)
    DirectWebhookConfig.objects.create(trigger=trigger)
    return trigger


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("make_trigger", "payload", "expected_provider", "kept_config"),
    [
        (
            _ngrok_trigger,
            lambda org: {"provider_type": "direct"},
            ProviderType.DIRECT,
            DirectWebhookConfig,
        ),
        (
            _direct_trigger,
            lambda org: {
                "provider_type": "ngrok",
                "ngrok_config": {"name": "ng", "auth_token_secret_id": _make_secret(org, "new").id, "domain": None},
            },
            ProviderType.NGROK,
            NgrokWebhookConfig,
        ),
        (_direct_trigger, lambda org: {"provider_type": None}, None, None),
    ],
    ids=["ngrok-to-direct", "direct-to-ngrok", "provider-cleared"],
)
def test_switching_provider_deletes_the_previous_providers_config(
    auth_client, default_org, make_trigger, payload, expected_provider, kept_config
):
    trigger = make_trigger(default_org, "switch-path")

    response = auth_client.patch(_trigger_detail(trigger), payload(default_org), format="json")

    assert response.status_code == 200, response.json()
    trigger.refresh_from_db()
    assert trigger.provider_type == expected_provider
    remaining = {
        config_model
        for config_model in (NgrokWebhookConfig, DirectWebhookConfig)
        if config_model.objects.filter(trigger=trigger).exists()
    }
    assert remaining == ({kept_config} if kept_config else set())


@pytest.mark.django_db
def test_same_provider_updates_its_config_in_place(auth_client, default_org):
    trigger = _ngrok_trigger(default_org, "same-provider")
    new_secret = _make_secret(default_org, "new")

    response = auth_client.patch(
        _trigger_detail(trigger),
        {"provider_type": "ngrok", "ngrok_config": {"name": "ng", "auth_token_secret_id": new_secret.id, "domain": None}},
        format="json",
    )

    assert response.status_code == 200, response.json()
    assert NgrokWebhookConfig.objects.get(trigger=trigger).auth_token_secret_id == new_secret.id


@pytest.mark.django_db
class TestWebhookTriggerTwilioOnlyVisibility:
    """Corrected: /api/webhook-triggers/ exposes every
    WebhookTrigger in the org regardless of what else references it.
    WebhookTrigger is a standalone resource — a row also reused by
    TwilioChannelSerializer (an AGENTS-domain concern) has no bearing on its
    visibility through this Flows endpoint."""

    def test_twilio_only_trigger_remains_visible(self, auth_client, default_org):
        from tables.models.webhook_models import RealtimeChannel, TwilioChannel

        twilio_only_trigger = WebhookTrigger.objects.create(
            path="twilio-only-path", provider_type=None, org=default_org
        )
        realtime_channel = RealtimeChannel.objects.create(
            name="twilio-only-channel", org=default_org
        )
        TwilioChannel.objects.create(
            channel=realtime_channel,
            account_sid="AC_test",
            auth_token_secret=_make_secret(default_org, "auth_test"),
            webhook_trigger=twilio_only_trigger,
        )

        listing = auth_client.get(reverse("webhooktrigger-list"))
        assert listing.status_code == 200
        ids = [row["id"] for row in listing.json()["results"]]
        assert twilio_only_trigger.id in ids

        detail = auth_client.get(
            reverse("webhooktrigger-detail", args=[twilio_only_trigger.id])
        )
        assert detail.status_code == 200

    def test_trigger_with_flow_node_and_twilio_only_trigger_both_remain_visible(
        self, auth_client, graph: Graph, default_org
    ):
        from tables.models.webhook_models import RealtimeChannel, TwilioChannel

        # A Twilio-only trigger in the same org, to prove it stays visible too.
        twilio_only_trigger = WebhookTrigger.objects.create(
            path="twilio-only-sibling", provider_type=None, org=default_org
        )
        realtime_channel = RealtimeChannel.objects.create(
            name="twilio-only-sibling-channel", org=default_org
        )
        TwilioChannel.objects.create(
            channel=realtime_channel,
            account_sid="AC_test",
            auth_token_secret=_make_secret(default_org, "auth_test"),
            webhook_trigger=twilio_only_trigger,
        )

        # A real flow-owned trigger: created via /api/webhook-triggers/, then
        # attached to a node by id (inline node creation was removed).
        trigger_response = auth_client.post(
            reverse("webhooktrigger-list"),
            {"path": "flow-owned-path", "provider_type": None},
            format="json",
        )
        assert trigger_response.status_code == 201, trigger_response.json()
        flow_owned_trigger_id = trigger_response.json()["id"]

        node_response = auth_client.post(
            reverse("webhooktriggernode-list"),
            {
                "node_name": "Flow owned trigger",
                "graph": graph.id,
                "python_code": {
                    "libraries": [],
                    "code": "def handler(event, context):\n    return event",
                    "entrypoint": "handler",
                    "global_kwargs": {},
                },
                "webhook_trigger": flow_owned_trigger_id,
                "metadata": {},
            },
            format="json",
        )
        assert node_response.status_code == 201, node_response.json()
        flow_owned_trigger = WebhookTrigger.objects.get(path="flow-owned-path")

        listing = auth_client.get(reverse("webhooktrigger-list"))
        assert listing.status_code == 200
        ids = [row["id"] for row in listing.json()["results"]]
        assert flow_owned_trigger.id in ids
        assert twilio_only_trigger.id in ids


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("method", "payload"),
    [
        ("put", {"path": "taken-path", "provider_type": "ngrok", "ngrok_config": {"name": "ng", "domain": None}}),
        # A PATCH that omits provider_type must still compare against the trigger's own provider.
        ("patch", {"path": "taken-path"}),
    ],
    ids=["full-update", "partial-update-without-provider"],
)
def test_renaming_a_trigger_onto_a_taken_path_is_a_400_not_an_integrity_error(
    auth_client, default_org, method, payload
):
    WebhookTrigger.objects.create(path="taken-path", provider_type=ProviderType.NGROK, org=default_org)
    trigger = _ngrok_trigger(default_org, "my-own-path")

    response = getattr(auth_client, method)(_trigger_detail(trigger), payload, format="json")

    assert response.status_code == 400, response.json()
    assert "already exists" in str(response.json()).lower()
    trigger.refresh_from_db()
    assert trigger.path == "my-own-path"


@pytest.mark.django_db
def test_renaming_a_trigger_onto_a_free_path_succeeds(auth_client, default_org):
    trigger = _ngrok_trigger(default_org, "original-path")

    response = auth_client.patch(_trigger_detail(trigger), {"path": "brand-new-unique-path"}, format="json")

    assert response.status_code == 200, response.json()
    trigger.refresh_from_db()
    assert trigger.path == "brand-new-unique-path"


_FORMAT_ERROR = "path: Path may only contain letters, numbers, hyphens, and underscores"

# Each breaks the path format. The slash cases also collide with another path once
# the webhook service strips "/" before it matches.
_MALFORMED_PATHS = ["foo/", "/foo", "foo/bar", "-foo", "foo bar"]


@pytest.mark.django_db
def test_a_path_with_a_slash_cannot_shadow_another_orgs_trigger(
    other_org_client, default_org
):
    _direct_trigger(default_org, "foo")

    response = other_org_client.post(
        reverse("webhooktrigger-list"),
        {"path": "foo/", "provider_type": "direct"},
        format="json",
    )

    assert response.status_code == 400, response.json()
    assert _FORMAT_ERROR in error_text(response.json())
    assert list(WebhookTrigger.objects.values_list("path", flat=True)) == ["foo"]


@pytest.mark.django_db
@pytest.mark.parametrize("path", _MALFORMED_PATHS)
def test_creating_a_trigger_with_a_malformed_path_is_a_400(auth_client, path):
    response = auth_client.post(
        reverse("webhooktrigger-list"),
        {"path": path, "provider_type": "direct"},
        format="json",
    )

    assert response.status_code == 400, response.json()
    assert _FORMAT_ERROR in error_text(response.json())
    assert not WebhookTrigger.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("path", _MALFORMED_PATHS)
def test_renaming_a_trigger_to_a_malformed_path_is_a_400(auth_client, default_org, path):
    trigger = _direct_trigger(default_org, "my-own-path")

    response = auth_client.patch(_trigger_detail(trigger), {"path": path}, format="json")

    assert response.status_code == 400, response.json()
    assert _FORMAT_ERROR in error_text(response.json())
    trigger.refresh_from_db()
    assert trigger.path == "my-own-path"


@pytest.mark.django_db
class TestWebhookTriggerCreateDoesNotMerge:
    """POSTing a `path` that collides with an existing trigger must
    never silently mutate/merge into that other row. `create()` is a plain
    insert; `validate()` (already covered by the tests above) is the
    only thing allowed to reject a request before it reaches `create()`."""

    def test_duplicate_path_and_provider_type_is_rejected_not_merged(
        self, auth_client, default_org
    ):
        """An exact (path, provider_type) duplicate must be rejected with a
        clean validation error, and must not mutate the existing row."""
        existing = WebhookTrigger.objects.create(
            path="dup-path-same-provider",
            provider_type=ProviderType.NGROK,
            org=default_org,
        )
        original_secret = _make_secret(default_org, "original-token")
        NgrokWebhookConfig.objects.create(
            trigger=existing,
            name="original-ngrok",
            auth_token_secret=original_secret,
        )
        hijack_secret = _make_secret(default_org, "hijack-token")

        response = auth_client.post(
            reverse("webhooktrigger-list"),
            {
                "path": "dup-path-same-provider",
                "provider_type": "ngrok",
                "ngrok_config": {
                    "name": "hijack-attempt",
                    "auth_token_secret_id": hijack_secret.id,
                    "domain": None,
                },
            },
            format="json",
        )

        assert response.status_code == 400
        # exactly one row for this (path, provider_type) — no merge, no new row
        assert (
            WebhookTrigger.objects.filter(
                path="dup-path-same-provider", provider_type=ProviderType.NGROK
            ).count()
            == 1
        )
        existing.refresh_from_db()
        assert existing.provider_type == ProviderType.NGROK
        ngrok_config = NgrokWebhookConfig.objects.get(trigger=existing)
        assert ngrok_config.name == "original-ngrok"
        assert ngrok_config.auth_token_secret_id == original_secret.id

    def test_same_path_different_provider_type_is_rejected(
        self, auth_client, default_org
    ):
        """Within an organization a path is unique whatever the provider.
        POSTing a new provider_type for an existing path must be rejected, not
        create a sibling row or hijack/mutate the existing one."""
        existing = WebhookTrigger.objects.create(
            path="shared-path-diff-provider",
            provider_type=ProviderType.DIRECT,
            org=default_org,
        )
        DirectWebhookConfig.objects.create(trigger=existing)

        secret = _make_secret(default_org, "new-token")
        response = auth_client.post(
            reverse("webhooktrigger-list"),
            {
                "path": "shared-path-diff-provider",
                "provider_type": "ngrok",
                "ngrok_config": {
                    "name": "new-ngrok-cfg",
                    "auth_token_secret_id": secret.id,
                    "domain": None,
                },
            },
            format="json",
        )

        assert response.status_code == 400, response.json()

        # the original row must be untouched — same provider, config intact
        existing.refresh_from_db()
        assert existing.provider_type == ProviderType.DIRECT
        assert DirectWebhookConfig.objects.filter(trigger=existing).exists()

        # no sibling row was created
        assert (
            WebhookTrigger.objects.filter(path="shared-path-diff-provider").count()
            == 1
        )

    def test_fresh_unique_path_creates_normally(self, auth_client, default_org):
        """No-regression sanity check: a normal POST with a fresh, unique
        path still creates a single new WebhookTrigger as before."""
        response = auth_client.post(
            reverse("webhooktrigger-list"),
            {"path": "brand-new-fresh-path", "provider_type": None},
            format="json",
        )

        assert response.status_code == 201, response.json()
        trigger = WebhookTrigger.objects.get(path="brand-new-fresh-path")
        assert trigger.provider_type is None
        assert trigger.org_id == default_org.id
        assert WebhookTrigger.objects.filter(path="brand-new-fresh-path").count() == 1


@pytest.mark.django_db
class TestWebhookTriggerPathPerOrganization:
    def test_the_same_org_cannot_create_a_path_twice(
        self, auth_client, other_org_client
    ):
        other_org_client.post(
            reverse("webhooktrigger-list"), {"path": "twice-in-one-org"}, format="json"
        )
        first = auth_client.post(
            reverse("webhooktrigger-list"), {"path": "twice-in-one-org"}, format="json"
        )

        second = auth_client.post(
            reverse("webhooktrigger-list"), {"path": "twice-in-one-org"}, format="json"
        )

        assert first.status_code == 201, first.json()
        assert second.status_code == 400, second.json()
        message = error_text(second.json())
        assert "A webhook trigger with this path already exists." in message
        # Another organization holds the path too; the refusal must not say so.
        assert "organization" not in message.lower() and "other" not in message.lower()

    def test_renaming_a_legacy_trigger_ends_its_old_url(self, auth_client, default_org):
        trigger = WebhookTrigger.objects.create(
            path="old-url-path", org=default_org, legacy_path_route=True
        )

        response = auth_client.patch(
            _trigger_detail(trigger), {"path": "new-url-path"}, format="json"
        )

        assert response.status_code == 200, response.json()
        assert response.json()["legacy_path_route"] is False
        trigger.refresh_from_db()
        assert (trigger.path, trigger.legacy_path_route) == ("new-url-path", False)

    @pytest.mark.parametrize(
        "payload",
        [{"path": "kept-old-url-path"}, {"provider_type": "direct"}],
        ids=["same-path", "other-field"],
    )
    def test_an_update_that_keeps_the_path_keeps_the_old_url(
        self, auth_client, default_org, payload
    ):
        trigger = WebhookTrigger.objects.create(
            path="kept-old-url-path", org=default_org, legacy_path_route=True
        )

        response = auth_client.patch(_trigger_detail(trigger), payload, format="json")

        assert response.status_code == 200, response.json()
        trigger.refresh_from_db()
        assert trigger.legacy_path_route is True

    def test_the_old_url_cannot_be_turned_on_when_creating(self, auth_client):
        response = auth_client.post(
            reverse("webhooktrigger-list"),
            {"path": "wants-old-url", "legacy_path_route": True},
            format="json",
        )

        assert response.status_code == 201, response.json()
        assert response.json()["legacy_path_route"] is False
        assert WebhookTrigger.objects.get(pk=response.json()["id"]).legacy_path_route is False

    @pytest.mark.parametrize(
        ("stored", "requested"), [(False, True), (True, False)], ids=["turn-on", "turn-off"]
    )
    def test_the_old_url_cannot_be_changed_by_an_update(
        self, auth_client, default_org, stored, requested
    ):
        trigger = WebhookTrigger.objects.create(
            path="fixed-old-url", org=default_org, legacy_path_route=stored
        )

        response = auth_client.patch(
            _trigger_detail(trigger), {"legacy_path_route": requested}, format="json"
        )

        assert response.status_code == 200, response.json()
        trigger.refresh_from_db()
        assert trigger.legacy_path_route is stored


@pytest.mark.django_db
class TestWebhookTriggerPublicId:
    """The first segment of the trigger's URL: generated once, then fixed for its life."""

    def test_a_created_trigger_gets_a_public_id_the_request_cannot_choose(self, auth_client):
        requested_id = uuid.uuid4()

        response = auth_client.post(
            reverse("webhooktrigger-list"),
            {"path": "gets-an-id", "public_id": str(requested_id)},
            format="json",
        )

        assert response.status_code == 201, response.json()
        trigger = WebhookTrigger.objects.get(pk=response.json()["id"])
        assert trigger.public_id != requested_id
        assert response.json()["public_id"] == trigger.public_id.hex

    @pytest.mark.parametrize(
        ("make_trigger", "payload"),
        [
            (_direct_trigger, {"path": "renamed-keeps-id"}),
            (_ngrok_trigger, {"provider_type": "direct"}),
            (_direct_trigger, {"public_id": "0123456789abcdef0123456789abcdef"}),
        ],
        ids=["rename", "provider-switch", "requested-id"],
    )
    def test_an_update_keeps_the_public_id(self, auth_client, default_org, make_trigger, payload):
        trigger = make_trigger(default_org, "keeps-its-id")
        original_id = trigger.public_id

        response = auth_client.patch(_trigger_detail(trigger), payload, format="json")

        assert response.status_code == 200, response.json()
        assert response.json()["public_id"] == original_id.hex
        trigger.refresh_from_db()
        assert trigger.public_id == original_id


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("tunnel_url", "telegram_linked", "legacy_path_route", "expected_urls"),
    [
        (
            "https://abcd1234.ngrok-free.app",
            False,
            False,
            ("https://abcd1234.ngrok-free.app/webhooks/{public_id}/my-trigger-path", None),
        ),
        # Telegram-linked triggers are routed the same way.
        (
            "https://abcd1234.ngrok-free.app",
            True,
            False,
            ("https://abcd1234.ngrok-free.app/webhooks/{public_id}/my-trigger-path", None),
        ),
        # A trigger from before the upgrade also shows the old URL it still answers on.
        (
            "https://abcd1234.ngrok-free.app/",
            False,
            True,
            (
                "https://abcd1234.ngrok-free.app/webhooks/{public_id}/my-trigger-path",
                "https://abcd1234.ngrok-free.app/webhooks/my-trigger-path",
            ),
        ),
        # No tunnel yet: no URL rather than "None/<path>".
        (None, False, True, (None, None)),
    ],
    ids=["tunnel-up", "telegram-linked", "legacy", "no-tunnel"],
)
def test_live_url_is_the_tunnel_base_plus_the_trigger_id_and_path(
    auth_client, default_org, tunnel_url, telegram_linked, legacy_path_route, expected_urls
):
    """The webhook service routes POST /webhooks/<public id>/<path>, so that is the URL to show."""
    trigger = _ngrok_trigger(default_org, "my-trigger-path")
    WebhookTrigger.objects.filter(pk=trigger.pk).update(legacy_path_route=legacy_path_route)
    if telegram_linked:
        TelegramTriggerNode.objects.create(
            node_name="tg-live-url-node",
            graph=Graph.objects.create(name="g-live-url", org=default_org),
            webhook_trigger=trigger,
        )

    with mock.patch(
        "tables.services.webhook_trigger_service.WebhookTriggerService.get_tunnel_url_for_trigger",
        return_value=tunnel_url,
    ):
        response = auth_client.get(_trigger_detail(trigger))

    assert response.status_code == 200, response.json()
    expected_live_url, expected_legacy_url = (
        None if url is None else url.format(public_id=trigger.public_id.hex)
        for url in expected_urls
    )
    assert (response.json()["live_url"], response.json()["legacy_url"]) == (
        expected_live_url,
        expected_legacy_url,
    )


@pytest.mark.django_db
class TestCrossTypeTriggerNodeConflictValidation:
    """A `WebhookTrigger` serves exactly one node type at a time -- once
    it's claimed by a `WebhookTriggerNode` or a `TelegramTriggerNode`,
    attaching the *other* node type to the same trigger is rejected. This
    is intentional: auth now lives on the trigger as a single fixed
    strategy (`WebhookTriggerAuth`, one-to-one on the trigger), so a shared
    trigger can never serve two different node types with two different
    auth expectations at once. Covered here at the serializer/API layer for
    both directions, an end-to-end check that the restriction also holds
    for real inbound dispatch, plus regression checks for the unaffected
    single-type flows and same-instance re-save."""

    def _webhook_node_payload(self, node_name, graph, webhook_trigger_id="__unset__"):
        payload = {
            "node_name": node_name,
            "graph": graph.id,
            "python_code": {
                "libraries": [],
                "code": "def handler(event, context):\n    return event",
                "entrypoint": "handler",
                "global_kwargs": {},
            },
            "metadata": {},
        }
        if webhook_trigger_id != "__unset__":
            payload["webhook_trigger"] = webhook_trigger_id
        return payload

    def _telegram_node_payload(self, node_name, graph, webhook_trigger_id="__unset__"):
        payload = {
            "node_name": node_name,
            "telegram_bot_api_key": "123456:ABC-DEF",
            "graph": graph.id,
            "fields": [],
        }
        if webhook_trigger_id != "__unset__":
            payload["webhook_trigger"] = webhook_trigger_id
        return payload

    def test_creating_telegram_node_on_trigger_already_claimed_by_webhook_node_rejected(
        self, auth_client, graph: Graph, default_org, mock_telegram_service
    ):
        trigger = WebhookTrigger.objects.create(
            path="claimed-by-webhook-node", provider_type=None, org=default_org
        )
        webhook_create = auth_client.post(
            reverse("webhooktriggernode-list"),
            self._webhook_node_payload("Webhook Owner", graph, trigger.id),
            format="json",
        )
        assert webhook_create.status_code == 201, webhook_create.json()

        response = auth_client.post(
            reverse("telegramtriggernode-list"),
            self._telegram_node_payload("Telegram Conflict", graph, trigger.id),
            format="json",
        )

        assert response.status_code == 400, response.json()
        assert not TelegramTriggerNode.objects.filter(
            node_name="Telegram Conflict", webhook_trigger=trigger
        ).exists()
        assert WebhookTriggerNode.objects.filter(
            node_name="Webhook Owner", webhook_trigger=trigger
        ).exists()

    def test_creating_webhook_node_on_trigger_already_claimed_by_telegram_node_rejected(
        self, auth_client, graph: Graph, default_org, mock_telegram_service
    ):
        trigger = WebhookTrigger.objects.create(
            path="claimed-by-telegram-node", provider_type=None, org=default_org
        )
        telegram_create = auth_client.post(
            reverse("telegramtriggernode-list"),
            self._telegram_node_payload("Telegram Owner", graph, trigger.id),
            format="json",
        )
        assert telegram_create.status_code == 201, telegram_create.json()

        response = auth_client.post(
            reverse("webhooktriggernode-list"),
            self._webhook_node_payload("Webhook Conflict", graph, trigger.id),
            format="json",
        )

        assert response.status_code == 400, response.json()
        assert not WebhookTriggerNode.objects.filter(
            node_name="Webhook Conflict", webhook_trigger=trigger
        ).exists()
        assert TelegramTriggerNode.objects.filter(
            node_name="Telegram Owner", webhook_trigger=trigger
        ).exists()

    def test_trigger_claimed_by_one_node_type_rejects_the_other_and_only_fans_out_to_the_first(
        self, auth_client, graph: Graph, default_org, mock_telegram_service, monkeypatch
    ):
        """End-to-end regression guard: a `WebhookTrigger` created through the
        real API and claimed by one node type must reject an attach attempt
        for the other node type, and an inbound event against that trigger
        must dispatch only to the node type that actually owns it -- not
        just pass serializer validation."""
        import json

        from tables.services import redis_pubsub
        from tables.services.session_manager_service import SessionManagerService
        from tables.models.session_models import Session

        trigger = WebhookTrigger.objects.create(
            path="single-attach-api-path", provider_type=ProviderType.DIRECT, org=default_org
        )
        webhook_create = auth_client.post(
            reverse("webhooktriggernode-list"),
            self._webhook_node_payload("Single API Webhook", graph, trigger.id),
            format="json",
        )
        assert webhook_create.status_code == 201, webhook_create.json()

        telegram_create = auth_client.post(
            reverse("telegramtriggernode-list"),
            self._telegram_node_payload("Rejected API Telegram", graph, trigger.id),
            format="json",
        )
        assert telegram_create.status_code == 400, telegram_create.json()
        assert not TelegramTriggerNode.objects.filter(
            node_name="Rejected API Telegram"
        ).exists()

        class _FakeGraphDump:
            def model_dump(self, mode=None):
                return {}

        class _FakeSessionData:
            graph = _FakeGraphDump()

        sm = SessionManagerService()
        monkeypatch.setattr(
            sm, "create_session_data", lambda session: _FakeSessionData()
        )
        monkeypatch.setattr(
            sm.redis_service, "publish_session_data", lambda **kwargs: 2
        )

        class _FakeRedis:
            def pubsub(self):
                return object()

            def keys(self, pattern):
                return []

        monkeypatch.setattr(
            redis_pubsub.RedisPubSub, "_create_redis_client", lambda self: _FakeRedis()
        )
        monkeypatch.setattr(redis_pubsub, "close_old_connections", lambda: None)
        svc = redis_pubsub.RedisPubSub()
        monkeypatch.setattr(svc, "_save_session_storage_files", lambda session: None)

        message = {
            "data": json.dumps(
                {
                    "path": trigger.path,
                    "payload": {"m": 1},
                    "config_id": f"direct:{default_org.id}:{trigger.path}",
                }
            )
        }

        svc.webhook_events_handler(message)

        # Only the webhook node (the trigger's actual owner) fans out --
        # the rejected telegram attach never got a chance to also receive it.
        assert Session.objects.filter(graph=graph).count() == 1

    def test_normal_single_type_webhook_node_create_update_detach_reattach_unaffected(
        self, auth_client, graph: Graph, default_org
    ):
        """Regression guard: the ordinary single-type flow (attach, re-save,
        detach, reattach to a different trigger) for `WebhookTriggerNode`
        must keep working unaffected by the new cross-type check."""
        trigger_a = WebhookTrigger.objects.create(
            path="webhook-node-flow-a", provider_type=None, org=default_org
        )
        trigger_b = WebhookTrigger.objects.create(
            path="webhook-node-flow-b", provider_type=None, org=default_org
        )

        create = auth_client.post(
            reverse("webhooktriggernode-list"),
            self._webhook_node_payload("Webhook Flow Node", graph, trigger_a.id),
            format="json",
        )
        assert create.status_code == 201, create.json()
        node_id = create.json()["id"]

        # re-save with the same trigger (legitimate owner re-saving itself)
        resave = auth_client.put(
            reverse("webhooktriggernode-detail", args=[node_id]),
            self._webhook_node_payload("Webhook Flow Node", graph, trigger_a.id),
            format="json",
        )
        assert resave.status_code == 200, resave.json()

        # detach
        detach = auth_client.put(
            reverse("webhooktriggernode-detail", args=[node_id]),
            self._webhook_node_payload("Webhook Flow Node", graph, None),
            format="json",
        )
        assert detach.status_code == 200, detach.json()
        assert detach.json()["webhook_trigger"] is None

        # reattach to a different trigger
        reattach = auth_client.put(
            reverse("webhooktriggernode-detail", args=[node_id]),
            self._webhook_node_payload("Webhook Flow Node", graph, trigger_b.id),
            format="json",
        )
        assert reattach.status_code == 200, reattach.json()
        assert reattach.json()["webhook_trigger"] == trigger_b.id

    def test_normal_single_type_telegram_node_create_update_detach_reattach_unaffected(
        self, auth_client, graph: Graph, default_org, mock_telegram_service
    ):
        """Regression guard: the ordinary single-type flow for
        `TelegramTriggerNode` must keep working unaffected."""
        trigger_a = WebhookTrigger.objects.create(
            path="telegram-node-flow-a", provider_type=None, org=default_org
        )
        trigger_b = WebhookTrigger.objects.create(
            path="telegram-node-flow-b", provider_type=None, org=default_org
        )

        create = auth_client.post(
            reverse("telegramtriggernode-list"),
            self._telegram_node_payload("Telegram Flow Node", graph, trigger_a.id),
            format="json",
        )
        assert create.status_code == 201, create.json()
        node_id = create.json()["id"]

        detach = auth_client.put(
            reverse("telegramtriggernode-detail", args=[node_id]),
            self._telegram_node_payload("Telegram Flow Node", graph, None),
            format="json",
        )
        assert detach.status_code == 200, detach.json()
        assert detach.json()["webhook_trigger"] is None

        reattach = auth_client.put(
            reverse("telegramtriggernode-detail", args=[node_id]),
            self._telegram_node_payload("Telegram Flow Node", graph, trigger_b.id),
            format="json",
        )
        assert reattach.status_code == 200, reattach.json()
        assert reattach.json()["webhook_trigger"] == trigger_b.id

    def test_updating_telegram_node_that_already_owns_its_trigger_not_spuriously_rejected(
        self, auth_client, graph: Graph, default_org, mock_telegram_service
    ):
        """A `TelegramTriggerNode` re-saving the SAME `webhook_trigger` it
        already legitimately owns (the only `telegram_trigger_nodes` row
        referencing that trigger IS this instance) must not be rejected as a
        conflict against itself."""
        trigger = WebhookTrigger.objects.create(
            path="telegram-self-owned", provider_type=None, org=default_org
        )
        create = auth_client.post(
            reverse("telegramtriggernode-list"),
            self._telegram_node_payload("Telegram Self Owned", graph, trigger.id),
            format="json",
        )
        assert create.status_code == 201, create.json()
        node_id = create.json()["id"]

        # re-save without changing the trigger
        resave = auth_client.put(
            reverse("telegramtriggernode-detail", args=[node_id]),
            self._telegram_node_payload("Telegram Self Owned", graph, trigger.id),
            format="json",
        )
        assert resave.status_code == 200, resave.json()
        assert resave.json()["webhook_trigger"] == trigger.id

        # change only an unrelated field, still referencing the same trigger
        rename = auth_client.put(
            reverse("telegramtriggernode-detail", args=[node_id]),
            self._telegram_node_payload("Telegram Self Owned Renamed", graph, trigger.id),
            format="json",
        )
        assert rename.status_code == 200, rename.json()
        assert TelegramTriggerNode.objects.get(id=node_id).node_name == (
            "Telegram Self Owned Renamed"
        )


@pytest.mark.django_db
class TestWebhookTriggerNodeHasNoAuthField:
    """Auth now lives exclusively on `WebhookTrigger` (see
    `webhook_trigger_api_test.py`'s trigger-level auth coverage and
    `test_webhook_trigger_service.py`), never on the node -- no
    `webhook_node_auth` field survives on `WebhookTriggerNodeSerializer`,
    not even read-only."""

    def test_created_node_has_no_webhook_node_auth_field(
        self, auth_client, graph: Graph
    ):
        payload = {
            "node_name": "No Node-Level Auth",
            "graph": graph.id,
            "python_code": {
                "libraries": [],
                "code": "def handler(event, context):\n    return event",
                "entrypoint": "handler",
                "global_kwargs": {},
            },
            "metadata": {},
        }
        response = auth_client.post(
            reverse("webhooktriggernode-list"), payload, format="json"
        )
        assert response.status_code == 201, response.json()
        assert "webhook_node_auth" not in response.json()

        node_id = response.json()["id"]
        detail = auth_client.get(reverse("webhooktriggernode-detail", args=[node_id]))
        assert detail.status_code == 200
        assert "webhook_node_auth" not in detail.json()


@pytest.mark.django_db
class TestWebhookTriggerAuthAPI:
    """Trigger-level `kind=webhook` (`EPICSTAFF_API_KEY`) and `kind=telegram`
    (`X-Telegram-Bot-Api-Secret-Token`) auth, both user-settable via
    `auth_secret_id`/`auth_kind` on `/api/webhook-triggers/`. See
    `WebhookTriggerService.set_trigger_auth_secret`."""

    def test_create_with_auth_secret_id_sets_webhook_kind_auth(
        self, auth_client, default_org
    ):
        secret = _make_secret(default_org, "epicstaff-api-key-value123-long-enough")

        response = auth_client.post(
            reverse("webhooktrigger-list"),
            {
                "path": "auth-create-path",
                "provider_type": None,
                "auth_secret_id": secret.id,
            },
            format="json",
        )

        assert response.status_code == 201, response.json()
        assert response.json()["auth"] == {
            "kind": "webhook",
            "secret_id": secret.id,
            "secret_tail": secret.tail,
        }

        from tables.models.webhook_models import WebhookTriggerAuth, WebhookTriggerAuthKind

        trigger = WebhookTrigger.objects.get(id=response.json()["id"])
        auth = WebhookTriggerAuth.objects.get(trigger=trigger)
        assert auth.kind == WebhookTriggerAuthKind.WEBHOOK
        assert auth.secret_id == secret.id

    def test_create_without_auth_secret_id_has_no_auth(self, auth_client):
        response = auth_client.post(
            reverse("webhooktrigger-list"),
            {"path": "auth-none-path", "provider_type": None},
            format="json",
        )

        assert response.status_code == 201, response.json()
        assert response.json()["auth"] is None

    def test_detail_returns_the_auth_secret_id_without_the_secret_name_or_value(
        self, auth_client, default_org
    ):
        secret_value = "detail-secret-id-value-long-enough-123"
        secret = _make_secret(default_org, secret_value)
        create = auth_client.post(
            reverse("webhooktrigger-list"),
            {"path": "auth-detail-secret-id-path", "provider_type": None, "auth_secret_id": secret.id},
            format="json",
        )
        assert create.status_code == 201, create.json()

        detail = auth_client.get(reverse("webhooktrigger-detail", args=[create.json()["id"]]))

        assert detail.status_code == 200, detail.json()
        assert detail.json()["auth"]["secret_id"] == secret.id
        assert "auth_secret_id" not in detail.json()
        body = detail.content.decode()
        assert secret.name not in body
        assert secret_value not in body

    def test_node_read_nests_the_trigger_auth_secret_id(
        self, auth_client, graph: Graph, default_org, mock_telegram_service
    ):
        secret = _make_secret(default_org, "TelegramNestedSecretIdLongEnoughValue")
        trigger = WebhookTrigger.objects.create(
            path="auth-nested-secret-id-path", provider_type=None, org=default_org
        )
        with mock.patch.object(WebhookTriggerService, "register_webhooks", return_value=True):
            WebhookTriggerService().set_trigger_auth_secret(
                trigger, secret=secret, kind=WebhookTriggerAuthKind.TELEGRAM
            )
            node = TelegramTriggerNode.objects.create(
                node_name="nested-secret-id-node", graph=graph, webhook_trigger=trigger
            )

            response = auth_client.get(reverse("telegramtriggernode-detail", args=[node.id]))

        assert response.status_code == 200, response.json()
        assert response.json()["webhook_trigger"]["auth"] == {
            "kind": "telegram",
            "secret_id": secret.id,
            "secret_tail": secret.tail,
        }

    def test_update_sets_and_replaces_auth_secret(self, auth_client, default_org):
        create = auth_client.post(
            reverse("webhooktrigger-list"),
            {"path": "auth-update-path", "provider_type": None},
            format="json",
        )
        assert create.status_code == 201, create.json()
        trigger_id = create.json()["id"]

        first_secret = _make_secret(default_org, "first-api-key-long-enough-value1")
        update = auth_client.patch(
            reverse("webhooktrigger-detail", args=[trigger_id]),
            {"auth_secret_id": first_secret.id},
            format="json",
        )
        assert update.status_code == 200, update.json()
        assert update.json()["auth"]["secret_tail"] == first_secret.tail

        second_secret = _make_secret(default_org, "second-api-key-2-long-enough-value")
        rotate = auth_client.patch(
            reverse("webhooktrigger-detail", args=[trigger_id]),
            {"auth_secret_id": second_secret.id},
            format="json",
        )
        assert rotate.status_code == 200, rotate.json()
        assert rotate.json()["auth"]["secret_tail"] == second_secret.tail

    def test_create_with_auth_kind_telegram_sets_telegram_kind_auth(
        self, auth_client, default_org
    ):
        secret = _make_secret(default_org, "TelegramSecretABC123LongEnoughValue")

        response = auth_client.post(
            reverse("webhooktrigger-list"),
            {
                "path": "auth-telegram-create-path",
                "provider_type": None,
                "auth_secret_id": secret.id,
                "auth_kind": "telegram",
            },
            format="json",
        )

        assert response.status_code == 201, response.json()
        assert response.json()["auth"] == {
            "kind": "telegram",
            "secret_id": secret.id,
            "secret_tail": secret.tail,
        }

        from tables.models.webhook_models import WebhookTriggerAuth, WebhookTriggerAuthKind

        trigger = WebhookTrigger.objects.get(id=response.json()["id"])
        auth = WebhookTriggerAuth.objects.get(trigger=trigger)
        assert auth.kind == WebhookTriggerAuthKind.TELEGRAM
        assert auth.secret_id == secret.id

    def test_updating_auth_secret_id_on_an_existing_telegram_trigger_infers_telegram_kind(
        self, auth_client, default_org
    ):
        """`auth_kind` is optional on update -- omitting it must infer the
        trigger's existing kind (telegram here), not silently default back
        to webhook. This is exactly the case that used to be rejected before
        the Telegram secret became user-settable."""
        first_secret = _make_secret(default_org, "TelegramSecretFirst1LongEnoughValue")
        create = auth_client.post(
            reverse("webhooktrigger-list"),
            {
                "path": "auth-telegram-update-path",
                "provider_type": None,
                "auth_secret_id": first_secret.id,
                "auth_kind": "telegram",
            },
            format="json",
        )
        assert create.status_code == 201, create.json()
        trigger_id = create.json()["id"]

        second_secret = _make_secret(default_org, "TelegramSecretSecond2LongEnoughValue")
        update = auth_client.patch(
            reverse("webhooktrigger-detail", args=[trigger_id]),
            {"auth_secret_id": second_secret.id},
            format="json",
        )

        assert update.status_code == 200, update.json()
        assert update.json()["auth"] == {
            "kind": "telegram",
            "secret_id": second_secret.id,
            "secret_tail": second_secret.tail,
        }

    def test_telegram_secret_with_disallowed_characters_is_rejected(
        self, auth_client, default_org
    ):
        bad_secret = _make_secret(default_org, "has a space!")

        response = auth_client.post(
            reverse("webhooktrigger-list"),
            {
                "path": "auth-telegram-bad-charset-path",
                "provider_type": None,
                "auth_secret_id": bad_secret.id,
                "auth_kind": "telegram",
            },
            format="json",
        )

        assert response.status_code == 400, response.json()

    def test_webhook_kind_secret_shorter_than_minimum_length_is_rejected(
        self, auth_client, default_org
    ):
        """`AUTH_SECRET_MIN_LENGTH = 32` (`WebhookTriggerService.set_trigger_auth_secret`)
        rejects any user-settable `kind=webhook` secret shorter than that,
        regardless of the Telegram charset validator."""
        short_secret = _make_secret(default_org, "short-webhook-secret-29-chars")

        response = auth_client.post(
            reverse("webhooktrigger-list"),
            {
                "path": "auth-webhook-too-short-path",
                "provider_type": None,
                "auth_secret_id": short_secret.id,
            },
            format="json",
        )

        assert response.status_code == 400, response.json()

        from tables.models.webhook_models import WebhookTriggerAuth

        assert not WebhookTriggerAuth.objects.filter(
            trigger__path="auth-webhook-too-short-path"
        ).exists()

    def test_telegram_kind_secret_shorter_than_minimum_length_is_rejected(
        self, auth_client, default_org
    ):
        """Same `AUTH_SECRET_MIN_LENGTH = 32` floor applies to `kind=telegram`
        secrets, checked before the Telegram charset validator runs."""
        short_secret = _make_secret(default_org, "TelegramShort1")

        response = auth_client.post(
            reverse("webhooktrigger-list"),
            {
                "path": "auth-telegram-too-short-path",
                "provider_type": None,
                "auth_secret_id": short_secret.id,
                "auth_kind": "telegram",
            },
            format="json",
        )

        assert response.status_code == 400, response.json()

        from tables.models.webhook_models import WebhookTriggerAuth

        assert not WebhookTriggerAuth.objects.filter(
            trigger__path="auth-telegram-too-short-path"
        ).exists()

    def test_explicit_auth_kind_conflicting_with_existing_kind_is_rejected(
        self, auth_client, default_org
    ):
        first_secret = _make_secret(default_org, "TelegramSecretConflict1LongEnoughValue")
        create = auth_client.post(
            reverse("webhooktrigger-list"),
            {
                "path": "auth-kind-conflict-path",
                "provider_type": None,
                "auth_secret_id": first_secret.id,
                "auth_kind": "telegram",
            },
            format="json",
        )
        assert create.status_code == 201, create.json()
        trigger_id = create.json()["id"]

        webhook_secret = _make_secret(default_org, "should-not-be-applied")
        response = auth_client.patch(
            reverse("webhooktrigger-detail", args=[trigger_id]),
            {"auth_secret_id": webhook_secret.id, "auth_kind": "webhook"},
            format="json",
        )

        assert response.status_code == 400, response.json()

    def test_setting_auth_on_a_trigger_already_used_for_twilio_is_rejected(
        self, auth_client, default_org
    ):
        from tables.models.webhook_models import WebhookTriggerAuth, WebhookTriggerAuthKind

        create = auth_client.post(
            reverse("webhooktrigger-list"),
            {"path": "auth-twilio-conflict-path", "provider_type": None},
            format="json",
        )
        assert create.status_code == 201, create.json()
        trigger_id = create.json()["id"]
        trigger = WebhookTrigger.objects.get(id=trigger_id)
        WebhookTriggerAuth.objects.create(
            trigger=trigger, kind=WebhookTriggerAuthKind.TWILIO
        )

        secret = _make_secret(default_org, "should-not-be-applied")
        response = auth_client.patch(
            reverse("webhooktrigger-detail", args=[trigger_id]),
            {"auth_secret_id": secret.id},
            format="json",
        )

        assert response.status_code == 400, response.json()

    def test_updating_telegram_auth_secret_with_registration_failure_still_saves_secret(
        self, auth_client, graph: Graph, default_org, mock_telegram_service
    ):
        """Regression: `register_telegram_trigger` runs
        AFTER `set_trigger_auth_secret` has already committed the new secret
        to the DB. If it raises (tunnel unavailable, Telegram API error,
        network failure), the new secret must NOT be rolled back -- the
        user's intent to set that secret was already correctly persisted --
        but the client must be told registration failed and will need a
        retry, via a 200 response carrying `telegram_registration_warning`,
        instead of an uncaught 500."""
        from tables.exceptions import RegisterTelegramTriggerError
        from tables.models.webhook_models import WebhookTriggerAuth

        first_secret = _make_secret(default_org, "FirstTelegramSecret1LongEnoughValue")
        create = auth_client.post(
            reverse("webhooktrigger-list"),
            {
                "path": "auth-telegram-resync-failure-path",
                "provider_type": None,
                "auth_secret_id": first_secret.id,
                "auth_kind": "telegram",
            },
            format="json",
        )
        assert create.status_code == 201, create.json()
        trigger_id = create.json()["id"]

        node_create = auth_client.post(
            reverse("telegramtriggernode-list"),
            {
                "node_name": "Resync Failure Node",
                "telegram_bot_api_key": "123456:ABC-DEF",
                "graph": graph.id,
                "fields": [],
                "webhook_trigger": trigger_id,
            },
            format="json",
        )
        assert node_create.status_code == 201, node_create.json()

        second_secret = _make_secret(default_org, "SecondTelegramSecret2LongEnoughValue")

        with mock.patch(
            "tables.services.telegram_trigger_service.TelegramTriggerService"
            ".register_telegram_trigger",
            side_effect=RegisterTelegramTriggerError(
                "Tunnel URL is not yet available, try again once the tunnel "
                "is established.",
                status_code=503,
            ),
        ):
            update = auth_client.patch(
                reverse("webhooktrigger-detail", args=[trigger_id]),
                {"auth_secret_id": second_secret.id},
                format="json",
            )

        # Not a 500, and not a 4xx/5xx that would imply the request itself
        # failed -- the secret write succeeded, only the side-effect resync
        # didn't.
        assert update.status_code == 200, update.json()
        assert update.json()["auth"]["secret_tail"] == second_secret.tail
        assert "telegram_registration_warning" in update.json()
        assert "retried" in update.json()["telegram_registration_warning"]

        # the new secret is persisted regardless of the resync failure
        auth = WebhookTriggerAuth.objects.get(trigger_id=trigger_id)
        assert auth.secret_id == second_secret.id

    def test_auth_kind_webhook_rejected_when_trigger_has_telegram_node(
        self, auth_client, graph: Graph, default_org, mock_telegram_service
    ):
        """A trigger already driving a `TelegramTriggerNode` can't be given
        `kind=webhook` auth -- Telegram never sends `EPICSTAFF_API_KEY`, so
        that would silently leave it unauthenticated against real traffic."""
        create = auth_client.post(
            reverse("webhooktrigger-list"),
            {"path": "kind-mismatch-webhook-on-telegram", "provider_type": None},
            format="json",
        )
        assert create.status_code == 201, create.json()
        trigger_id = create.json()["id"]

        node_create = auth_client.post(
            reverse("telegramtriggernode-list"),
            {
                "node_name": "Mismatch Telegram Node",
                "graph": graph.id,
                "fields": [],
                "webhook_trigger": trigger_id,
            },
            format="json",
        )
        assert node_create.status_code == 201, node_create.json()

        secret = _make_secret(default_org, "should-not-be-applied-webhook-kind")
        response = auth_client.patch(
            reverse("webhooktrigger-detail", args=[trigger_id]),
            {"auth_secret_id": secret.id, "auth_kind": "webhook"},
            format="json",
        )

        assert response.status_code == 400, response.json()

    def test_auth_kind_telegram_rejected_when_trigger_has_webhook_node(
        self, auth_client, graph: Graph, default_org
    ):
        """Symmetric case: a trigger already driving a `WebhookTriggerNode`
        can't be given `kind=telegram` auth."""
        create = auth_client.post(
            reverse("webhooktrigger-list"),
            {"path": "kind-mismatch-telegram-on-webhook", "provider_type": None},
            format="json",
        )
        assert create.status_code == 201, create.json()
        trigger_id = create.json()["id"]

        node_create = auth_client.post(
            reverse("webhooktriggernode-list"),
            {
                "node_name": "Mismatch Webhook Node",
                "graph": graph.id,
                "python_code": {
                    "libraries": [],
                    "code": "def handler(event, context):\n    return event",
                    "entrypoint": "handler",
                    "global_kwargs": {},
                },
                "webhook_trigger": trigger_id,
                "metadata": {},
            },
            format="json",
        )
        assert node_create.status_code == 201, node_create.json()

        secret = _make_secret(default_org, "should-not-be-applied-telegram-kind")
        response = auth_client.patch(
            reverse("webhooktrigger-detail", args=[trigger_id]),
            {"auth_secret_id": secret.id, "auth_kind": "telegram"},
            format="json",
        )

        assert response.status_code == 400, response.json()

    def test_auth_kind_twilio_reservation_on_bare_trigger_succeeds(self, auth_client):
        """`kind=twilio` may be reserved on a bare trigger (no node attached
        yet, no secret) -- the real secret is filled in later once a
        `TwilioChannel` claims the reservation."""
        response = auth_client.post(
            reverse("webhooktrigger-list"),
            {
                "path": "twilio-reservation-bare-path",
                "provider_type": None,
                "auth_kind": "twilio",
            },
            format="json",
        )

        assert response.status_code == 201, response.json()
        assert response.json()["auth"] == {
            "kind": "twilio",
            "secret_id": None,
            "secret_tail": None,
        }

    def test_auth_kind_twilio_with_secret_is_rejected(self, auth_client, default_org):
        """`kind=twilio` is a bare reservation -- it must not accept a
        secret directly through this endpoint."""
        secret = _make_secret(default_org, "should-not-be-applied-twilio-kind")

        response = auth_client.post(
            reverse("webhooktrigger-list"),
            {
                "path": "twilio-reservation-with-secret-path",
                "provider_type": None,
                "auth_kind": "twilio",
                "auth_secret_id": secret.id,
            },
            format="json",
        )

        assert response.status_code == 400, response.json()

    def test_a_create_refused_on_its_auth_leaves_no_trigger_behind(
        self, auth_client, default_org
    ):
        secret = _make_secret(default_org, "should-not-be-applied-twilio-kind")

        response = auth_client.post(
            reverse("webhooktrigger-list"),
            {
                "path": "refused-auth-create-path",
                "provider_type": None,
                "auth_kind": "twilio",
                "auth_secret_id": secret.id,
            },
            format="json",
        )

        assert response.status_code == 400, response.json()
        assert "bare reservation" in error_text(response.json())
        assert not WebhookTrigger.all_objects.filter(path="refused-auth-create-path").exists()

    def test_reserved_twilio_trigger_rejects_telegram_node_attach(
        self, auth_client, graph: Graph
    ):
        """A `kind=twilio`-reserved trigger never reaches `src/webhook`'s
        generic ingress -- attaching a `TelegramTriggerNode` to it would
        silently orphan that node."""
        create = auth_client.post(
            reverse("webhooktrigger-list"),
            {
                "path": "twilio-reserved-rejects-telegram-node",
                "provider_type": None,
                "auth_kind": "twilio",
            },
            format="json",
        )
        assert create.status_code == 201, create.json()
        trigger_id = create.json()["id"]

        node_create = auth_client.post(
            reverse("telegramtriggernode-list"),
            {
                "node_name": "Should Not Attach",
                "graph": graph.id,
                "fields": [],
                "webhook_trigger": trigger_id,
            },
            format="json",
        )

        assert node_create.status_code == 400, node_create.json()

    def test_reserved_twilio_trigger_rejects_webhook_node_attach(
        self, auth_client, graph: Graph
    ):
        """Symmetric case: a `kind=twilio`-reserved trigger also rejects a
        `WebhookTriggerNode` attach attempt."""
        create = auth_client.post(
            reverse("webhooktrigger-list"),
            {
                "path": "twilio-reserved-rejects-webhook-node",
                "provider_type": None,
                "auth_kind": "twilio",
            },
            format="json",
        )
        assert create.status_code == 201, create.json()
        trigger_id = create.json()["id"]

        node_create = auth_client.post(
            reverse("webhooktriggernode-list"),
            {
                "node_name": "Should Not Attach Webhook",
                "graph": graph.id,
                "python_code": {
                    "libraries": [],
                    "code": "def handler(event, context):\n    return event",
                    "entrypoint": "handler",
                    "global_kwargs": {},
                },
                "webhook_trigger": trigger_id,
                "metadata": {},
            },
            format="json",
        )

        assert node_create.status_code == 400, node_create.json()

    def test_updating_webhook_kind_auth_secret_has_no_registration_warning_field(
        self, auth_client, default_org
    ):
        """Sanity check: `telegram_registration_warning` only ever appears
        for `kind=telegram` updates -- a plain `kind=webhook` secret update
        (no Telegram resync involved at all) must never carry it."""
        secret = _make_secret(default_org, "plain-webhook-secret-value-long-enough")
        create = auth_client.post(
            reverse("webhooktrigger-list"),
            {
                "path": "auth-webhook-no-warning-path",
                "provider_type": None,
                "auth_secret_id": secret.id,
            },
            format="json",
        )
        assert create.status_code == 201, create.json()
        assert "telegram_registration_warning" not in create.json()

    def test_auth_kind_telegram_rejected_on_direct_trigger_without_public_https(
        self, auth_client, default_org, server_without_public_https
    ):
        """Telegram's `setWebhook` would target an address it cannot call."""
        secret = _make_secret(default_org, "TelegramSecretDirectReject1")

        response = auth_client.post(
            reverse("webhooktrigger-list"),
            {
                "path": "auth-telegram-direct-reject-path",
                "provider_type": "direct",
                "auth_secret_id": secret.id,
                "auth_kind": "telegram",
            },
            format="json",
        )

        assert response.status_code == 400, response.json()
        assert "public https address" in error_text(response.json())

    def test_auth_kind_telegram_accepted_on_direct_trigger_with_public_https(
        self, auth_client, default_org, server_with_public_https
    ):
        secret = _make_secret(default_org, "TelegramSecretPublicHttpsAccepted123")

        response = auth_client.post(
            reverse("webhooktrigger-list"),
            {
                "path": "auth-telegram-direct-accept-path",
                "provider_type": "direct",
                "auth_secret_id": secret.id,
                "auth_kind": "telegram",
            },
            format="json",
        )

        assert response.status_code == 201, response.json()
        assert response.json()["auth"]["kind"] == "telegram"
        auth = WebhookTriggerAuth.objects.get(trigger_id=response.json()["id"])
        assert (auth.kind, auth.secret_id) == (WebhookTriggerAuthKind.TELEGRAM, secret.id)

    def test_auth_kind_twilio_rejected_on_direct_trigger_without_public_https(
        self, auth_client, server_without_public_https
    ):
        response = auth_client.post(
            reverse("webhooktrigger-list"),
            {
                "path": "auth-twilio-direct-reject-path",
                "provider_type": "direct",
                "auth_kind": "twilio",
            },
            format="json",
        )

        assert response.status_code == 400, response.json()
        assert "public https address" in error_text(response.json())

    def test_auth_kind_webhook_allowed_on_direct_trigger_without_public_https(
        self, auth_client, default_org, server_without_public_https
    ):
        """A plain webhook needs no public address: that is local development."""
        secret = _make_secret(default_org, "webhook-kind-direct-allowed-value1")

        response = auth_client.post(
            reverse("webhooktrigger-list"),
            {
                "path": "auth-webhook-direct-allowed-path",
                "provider_type": "direct",
                "auth_secret_id": secret.id,
                "auth_kind": "webhook",
            },
            format="json",
        )

        assert response.status_code == 201, response.json()
        assert response.json()["auth"]["kind"] == "webhook"


@pytest.fixture
def viewer_client(default_org, django_user_model):
    role_viewer = Role.objects.get(
        name=BuiltInRole.VIEWER, is_built_in=True, org__isnull=True
    )
    user = django_user_model.objects.create_user(
        email="webhook-rbac-viewer@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=default_org, role=role_viewer)
    client = APIClient()
    client.force_authenticate(user=user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(default_org.id))
    return client


@pytest.fixture
def member_client(default_org, django_user_model):
    role_member = Role.objects.get(
        name=BuiltInRole.MEMBER, is_built_in=True, org__isnull=True
    )
    user = django_user_model.objects.create_user(
        email="webhook-rbac-member@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=default_org, role=role_member)
    client = APIClient()
    client.force_authenticate(user=user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(default_org.id))
    return client


@pytest.fixture
def flows_only_client(default_org, django_user_model):
    """A custom role holding full FLOWS access but no `webhooks` permission
    row at all -- proves the view is not (still) reading the FLOWS bit."""
    role = Role.objects.create(name="Flows Only", org=default_org, is_built_in=False)
    RolePermission.objects.create(role=role, resource_type="flows", permissions=31)
    user = django_user_model.objects.create_user(
        email="webhook-rbac-flows-only@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=default_org, role=role)
    client = APIClient()
    client.force_authenticate(user=user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(default_org.id))
    return client


@pytest.mark.django_db
class TestWebhookTriggerRbacResourceType:
    """WebhookTriggerViewSet must be gated by the dedicated `webhooks` RBAC
    resource -- not `llm_configs` (the pre-fix value) and not `flows` (an
    alternative the ticket considered and rejected in favor of a dedicated
    resource)."""

    def test_viewer_can_read_but_not_write(self, viewer_client, default_org):
        trigger = WebhookTrigger.objects.create(
            org=default_org, path="viewer-read-only", provider_type=None
        )

        list_resp = viewer_client.get(reverse("webhooktrigger-list"))
        assert list_resp.status_code == 200

        detail_resp = viewer_client.get(
            reverse("webhooktrigger-detail", args=[trigger.id])
        )
        assert detail_resp.status_code == 200

        create_resp = viewer_client.post(
            reverse("webhooktrigger-list"),
            {"path": "viewer-should-fail", "provider_type": None},
            format="json",
        )
        assert create_resp.status_code == 403

    def test_member_has_full_crud(self, member_client):
        create_resp = member_client.post(
            reverse("webhooktrigger-list"),
            {"path": "member-can-create", "provider_type": None},
            format="json",
        )
        assert create_resp.status_code == 201, create_resp.json()
        trigger_id = create_resp.json()["id"]

        update_resp = member_client.patch(
            reverse("webhooktrigger-detail", args=[trigger_id]),
            {"path": "member-can-update"},
            format="json",
        )
        assert update_resp.status_code == 200, update_resp.json()

        delete_resp = member_client.delete(
            reverse("webhooktrigger-detail", args=[trigger_id])
        )
        assert delete_resp.status_code == 204

    def test_flows_permission_alone_does_not_grant_webhook_access(
        self, flows_only_client
    ):
        """A role with full FLOWS access but nothing on `webhooks` must be
        denied -- the view is gated by webhooks, not flows."""
        response = flows_only_client.post(
            reverse("webhooktrigger-list"),
            {"path": "flows-only-should-fail", "provider_type": None},
            format="json",
        )
        assert response.status_code == 403



@pytest.mark.django_db
class TestBinnedTriggerNodeStillClaimsItsTrigger:
    """A trigger node in the recycle bin keeps its trigger until it's purged,
    so restoring its flow can't give one trigger two node types."""

    def _bin_webhook_node_without_auth(self, default_org, trigger):
        binned_flow = Graph.objects.create(org=default_org, name="Binned flow")
        WebhookTriggerNode.objects.create(
            node_name="Binned webhook node",
            graph=binned_flow,
            webhook_trigger=trigger,
            python_code=PythonCode.objects.create(
                code="def handler(event, context):\n    return event", entrypoint="handler"
            ),
        )
        # No auth row: the node-type check alone must see the binned node.
        WebhookTriggerAuth.objects.filter(trigger=trigger).delete()
        binned_flow.delete()

    def test_telegram_node_cannot_take_a_trigger_held_by_a_binned_webhook_node(
        self, auth_client, graph: Graph, default_org, mock_telegram_service
    ):
        trigger = WebhookTrigger.objects.create(path="held-by-binned-node", provider_type=None, org=default_org)
        self._bin_webhook_node_without_auth(default_org, trigger)

        response = auth_client.post(
            reverse("telegramtriggernode-list"),
            TestCrossTypeTriggerNodeConflictValidation()._telegram_node_payload("Telegram", graph, trigger.id),
            format="json",
        )

        assert response.status_code == 400, response.json()

    def test_twilio_cannot_reserve_a_trigger_held_by_a_binned_webhook_node(self, default_org):
        trigger = WebhookTrigger.objects.create(path="twilio-held-by-binned", provider_type=None, org=default_org)
        self._bin_webhook_node_without_auth(default_org, trigger)

        with pytest.raises(ValueError, match="already has a webhook or Telegram trigger node"):
            # A Twilio reservation takes no secret; a TwilioChannel fills it in.
            WebhookTriggerService().set_trigger_auth_secret(trigger, None, kind=WebhookTriggerAuthKind.TWILIO)
