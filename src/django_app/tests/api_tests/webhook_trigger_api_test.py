import itertools
import uuid
from unittest import mock

import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from rbac.models import Organization, OrganizationUser, Role, RolePermission
from rbac.models.enums import BuiltInRole
from tables.models import PythonCode
from tables.models.graph_models import Graph, TelegramTriggerNode, WebhookTriggerNode
from tables.models.webhook_models import (
    WebhookTrigger,
    WebhookTriggerAuth,
    WebhookTriggerAuthKind,
)
from tables.services.secrets import secret_service
from tables.services.webhook_trigger_service import WebhookTriggerService

from tests.error_envelope import error_text

_secret_name_counter = itertools.count(1)


def _make_secret(org, text):
    return secret_service.create(
        text=text, org=org, name=f"webhook-test-secret-{next(_secret_name_counter)}"
    )


@pytest.fixture(autouse=True)
def _reachable_server(server_with_public_https):
    """Telegram can call this server unless a test asks for
    `server_without_public_https`, which runs after this autouse fixture and so
    overrides it."""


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


def _trigger_detail(trigger_or_id):
    trigger_id = getattr(trigger_or_id, "id", trigger_or_id)
    return reverse("webhooktrigger-detail", args=[trigger_id])


def _trigger(org, path, **fields):
    return WebhookTrigger.objects.create(path=path, org=org, **fields)


def _create_trigger(client, payload):
    return client.post(reverse("webhooktrigger-list"), payload, format="json")


def _webhook_node_payload(node_name, graph, webhook_trigger_id=None):
    return {
        "node_name": node_name,
        "graph": graph.id,
        "python_code": {
            "libraries": [],
            "code": "def handler(event, context):\n    return event",
            "entrypoint": "handler",
            "global_kwargs": {},
        },
        "webhook_trigger": webhook_trigger_id,
        "metadata": {},
    }


def _telegram_node_payload(node_name, graph, webhook_trigger_id=None):
    return {
        "node_name": node_name,
        "telegram_bot_api_key": "123456:ABC-DEF",
        "graph": graph.id,
        "fields": [],
        "webhook_trigger": webhook_trigger_id,
    }


NODE_TYPES = {
    "webhook": ("webhooktriggernode", _webhook_node_payload, WebhookTriggerNode),
    "telegram": ("telegramtriggernode", _telegram_node_payload, TelegramTriggerNode),
}


# ---------------------------------------------------------------------------
# Trigger nodes
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_a_webhook_trigger_node_reads_its_trigger_nested(auth_client, graph: Graph, default_org):
    """The write side takes and returns the trigger id; reads expand it to the
    trigger's path and live URL."""
    trigger = _trigger(default_org, "myWebhookForGet")

    create = auth_client.post(
        reverse("webhooktriggernode-list"),
        _webhook_node_payload("Get Nested Trigger", graph, trigger.id),
        format="json",
    )
    detail = auth_client.get(reverse("webhooktriggernode-detail", args=[create.json()["id"]]))

    assert create.status_code == 201, create.json()
    assert create.json()["webhook_trigger"] == trigger.id
    assert detail.status_code == 200, detail.json()
    nested = detail.json()["webhook_trigger"]
    assert (nested["id"], nested["path"], nested["live_url"]) == (
        trigger.id,
        "myWebhookForGet",
        f"https://staff.example.com/webhooks/{trigger.public_id.hex}/myWebhookForGet",
    )


@pytest.mark.django_db
def test_a_node_cannot_reference_another_orgs_trigger(auth_client, graph: Graph, other_org):
    other_trigger = _trigger(other_org, "cross-org-int-ref")

    response = auth_client.post(
        reverse("webhooktriggernode-list"),
        _webhook_node_payload("Cross org int ref", graph, other_trigger.id),
        format="json",
    )

    assert response.status_code == 400, response.json()
    assert not WebhookTriggerNode.objects.filter(webhook_trigger=other_trigger).exists()


@pytest.mark.django_db
class TestOneTriggerServesOneNodeType:
    """Auth lives on the trigger as a single strategy, so a trigger claimed by one
    node type refuses the other."""

    @pytest.mark.parametrize(
        ("owner", "intruder"), [("webhook", "telegram"), ("telegram", "webhook")]
    )
    def test_the_other_node_type_cannot_attach(
        self, auth_client, graph: Graph, default_org, mock_telegram_service, owner, intruder
    ):
        trigger = _trigger(default_org, "claimed-trigger")
        owner_route, owner_payload, owner_model = NODE_TYPES[owner]
        intruder_route, intruder_payload, intruder_model = NODE_TYPES[intruder]
        owner_create = auth_client.post(
            reverse(f"{owner_route}-list"), owner_payload("Owner", graph, trigger.id), format="json"
        )
        assert owner_create.status_code == 201, owner_create.json()

        response = auth_client.post(
            reverse(f"{intruder_route}-list"),
            intruder_payload("Intruder", graph, trigger.id),
            format="json",
        )

        assert response.status_code == 400, response.json()
        assert not intruder_model.objects.filter(webhook_trigger=trigger).exists()
        assert owner_model.objects.filter(node_name="Owner", webhook_trigger=trigger).exists()

    @pytest.mark.parametrize("node_type", ["webhook", "telegram"])
    def test_a_node_re_saving_the_trigger_it_owns_is_not_a_conflict(
        self, auth_client, graph: Graph, default_org, mock_telegram_service, node_type
    ):
        trigger = _trigger(default_org, "self-owned")
        route, payload, model = NODE_TYPES[node_type]
        create = auth_client.post(
            reverse(f"{route}-list"), payload("Self Owned", graph, trigger.id), format="json"
        )
        assert create.status_code == 201, create.json()

        resave = auth_client.put(
            reverse(f"{route}-detail", args=[create.json()["id"]]),
            payload("Self Owned Renamed", graph, trigger.id),
            format="json",
        )

        assert resave.status_code == 200, resave.json()
        node = model.objects.get(id=create.json()["id"])
        assert (node.node_name, node.webhook_trigger_id) == ("Self Owned Renamed", trigger.id)

    def test_a_binned_node_still_claims_its_trigger(
        self, auth_client, graph: Graph, default_org, mock_telegram_service
    ):
        """A binned node keeps its trigger until purged, so restoring its flow can't
        give one trigger two node types."""
        trigger = _trigger(default_org, "held-by-binned-node")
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

        response = auth_client.post(
            reverse("telegramtriggernode-list"),
            _telegram_node_payload("Telegram", graph, trigger.id),
            format="json",
        )

        assert response.status_code == 400, response.json()


# ---------------------------------------------------------------------------
# Trigger path
# ---------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["put", "patch"])
def test_renaming_a_trigger_onto_a_taken_path_is_a_400_not_an_integrity_error(
    auth_client, default_org, method
):
    _trigger(default_org, "taken-path")
    trigger = _trigger(default_org, "my-own-path")

    response = getattr(auth_client, method)(
        _trigger_detail(trigger), {"path": "taken-path"}, format="json"
    )

    assert response.status_code == 400, response.json()
    trigger.refresh_from_db()
    assert trigger.path == "my-own-path"


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("method", "path"),
    [
        # The slash cases would also collide with another org's path once the webhook
        # service strips "/" before it matches.
        ("post", "foo/"),
        ("post", "-foo"),
        ("post", "foo bar"),
        ("patch", "foo/bar"),
    ],
)
def test_a_malformed_path_is_refused(auth_client, default_org, method, path):
    existing = _trigger(default_org, "my-own-path")

    if method == "post":
        response = _create_trigger(auth_client, {"path": path})
    else:
        response = auth_client.patch(_trigger_detail(existing), {"path": path}, format="json")

    assert response.status_code == 400, response.json()
    assert list(WebhookTrigger.all_objects.values_list("path", flat=True)) == ["my-own-path"]


@pytest.mark.django_db
def test_a_duplicate_path_is_rejected_not_merged_into_the_existing_trigger(
    auth_client, default_org
):
    existing = _trigger(default_org, "dup-path")
    original_secret = _make_secret(default_org, "original-webhook-secret-value-0123456789")
    WebhookTriggerService().set_trigger_auth_secret(
        existing, secret=original_secret, kind=WebhookTriggerAuthKind.WEBHOOK
    )
    hijack_secret = _make_secret(default_org, "hijack-webhook-secret-value-0123456789ab")

    response = _create_trigger(
        auth_client, {"path": "dup-path", "auth_secret_id": hijack_secret.id, "is_enabled": False}
    )

    assert response.status_code == 400, response.json()
    assert WebhookTrigger.objects.filter(path="dup-path").count() == 1
    existing.refresh_from_db()
    assert existing.is_enabled is True
    assert WebhookTriggerAuth.objects.get(trigger=existing).secret_id == original_secret.id


@pytest.mark.django_db
def test_a_path_is_unique_per_organization(auth_client, other_org_client, default_org, other_org):
    other = _create_trigger(other_org_client, {"path": "twice-in-one-org"})
    first = _create_trigger(auth_client, {"path": "twice-in-one-org"})

    second = _create_trigger(auth_client, {"path": "twice-in-one-org"})

    assert other.status_code == 201, other.json()
    assert first.status_code == 201, first.json()
    assert second.status_code == 400, second.json()
    # Another organization holds the path too; the refusal must not say so.
    message = error_text(second.json()).lower()
    assert "organization" not in message and "other" not in message
    assert set(
        WebhookTrigger.objects.filter(path="twice-in-one-org").values_list("org_id", flat=True)
    ) == {default_org.id, other_org.id}


# ---------------------------------------------------------------------------
# The old one-segment URL and the public id
# ---------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("payload", "keeps_old_url"),
    [
        ({"path": "new-url-path"}, False),
        ({"path": "old-url-path"}, True),
        ({"is_enabled": False}, True),
    ],
    ids=["rename", "same-path", "other-field"],
)
def test_only_a_rename_ends_a_legacy_triggers_old_url(
    auth_client, default_org, payload, keeps_old_url
):
    trigger = _trigger(default_org, "old-url-path", legacy_path_route=True)

    response = auth_client.patch(_trigger_detail(trigger), payload, format="json")

    assert response.status_code == 200, response.json()
    assert response.json()["legacy_path_route"] is keeps_old_url
    trigger.refresh_from_db()
    assert trigger.legacy_path_route is keeps_old_url


@pytest.mark.django_db
def test_the_old_url_cannot_be_turned_on_by_a_request(auth_client, default_org):
    """The one-segment URL carries no org, so a request must never claim it."""
    created = _create_trigger(auth_client, {"path": "wants-old-url", "legacy_path_route": True})
    trigger = _trigger(default_org, "fixed-old-url")
    updated = auth_client.patch(
        _trigger_detail(trigger), {"legacy_path_route": True}, format="json"
    )

    assert created.status_code == 201, created.json()
    assert WebhookTrigger.objects.get(pk=created.json()["id"]).legacy_path_route is False
    assert updated.status_code == 200, updated.json()
    trigger.refresh_from_db()
    assert trigger.legacy_path_route is False


@pytest.mark.django_db
class TestWebhookTriggerPublicId:
    """The first segment of the trigger's URL: generated once, then fixed for its life."""

    def test_a_created_trigger_gets_a_public_id_the_request_cannot_choose(self, auth_client):
        requested_id = uuid.uuid4()

        response = _create_trigger(
            auth_client, {"path": "gets-an-id", "public_id": str(requested_id)}
        )

        assert response.status_code == 201, response.json()
        trigger = WebhookTrigger.objects.get(pk=response.json()["id"])
        assert trigger.public_id != requested_id
        assert response.json()["public_id"] == trigger.public_id.hex

    @pytest.mark.parametrize(
        "payload",
        [{"path": "renamed-keeps-id"}, {"public_id": "0123456789abcdef0123456789abcdef"}],
        ids=["rename", "requested-id"],
    )
    def test_an_update_keeps_the_public_id(self, auth_client, default_org, payload):
        trigger = _trigger(default_org, "keeps-its-id")
        original_id = trigger.public_id

        response = auth_client.patch(_trigger_detail(trigger), payload, format="json")

        assert response.status_code == 200, response.json()
        assert response.json()["public_id"] == original_id.hex
        trigger.refresh_from_db()
        assert trigger.public_id == original_id


# ---------------------------------------------------------------------------
# Trigger auth
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestWebhookTriggerAuthAPI:
    """Trigger-level `kind=webhook` (`EPICSTAFF_API_KEY`) and `kind=telegram`
    (`X-Telegram-Bot-Api-Secret-Token`) auth, both set via
    `auth_secret_id`/`auth_kind` on `/api/webhook-triggers/`."""

    @pytest.mark.parametrize(
        ("auth_kind", "secret_text", "stored_kind"),
        [
            (None, "epicstaff-api-key-value123-long-enough", WebhookTriggerAuthKind.WEBHOOK),
            ("telegram", "TelegramSecretABC123LongEnoughValue", WebhookTriggerAuthKind.TELEGRAM),
        ],
        ids=["webhook-by-default", "telegram"],
    )
    def test_create_with_a_secret_stores_the_auth(
        self, auth_client, default_org, auth_kind, secret_text, stored_kind
    ):
        secret = _make_secret(default_org, secret_text)
        payload = {"path": "auth-create-path", "auth_secret_id": secret.id}
        if auth_kind:
            payload["auth_kind"] = auth_kind

        response = _create_trigger(auth_client, payload)

        assert response.status_code == 201, response.json()
        assert response.json()["auth"] == {
            "kind": stored_kind.value,
            "secret_id": secret.id,
            "secret_tail": secret.tail,
        }
        auth = WebhookTriggerAuth.objects.get(trigger_id=response.json()["id"])
        assert (auth.kind, auth.secret_id) == (stored_kind, secret.id)

    def test_detail_returns_the_auth_secret_id_and_its_name_without_the_value(
        self, auth_client, default_org
    ):
        secret_value = "detail-secret-id-value-long-enough-123"
        secret = _make_secret(default_org, secret_value)
        create = _create_trigger(
            auth_client, {"path": "auth-detail-secret-id-path", "auth_secret_id": secret.id}
        )
        assert create.status_code == 201, create.json()

        detail = auth_client.get(_trigger_detail(create.json()["id"]))

        assert detail.status_code == 200, detail.json()
        assert detail.json()["auth"]["secret_id"] == secret.id
        assert detail.json()["reference_names"] == {"auth_secret_id": secret.name}
        assert secret_value not in detail.content.decode()

    def test_node_read_nests_the_trigger_auth(
        self, auth_client, graph: Graph, default_org, mock_telegram_service
    ):
        secret = _make_secret(default_org, "TelegramNestedSecretIdLongEnoughValue")
        trigger = _trigger(default_org, "auth-nested-secret-id-path")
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

    @pytest.mark.parametrize(
        ("auth_kind", "first_text", "second_text"),
        [
            (None, "first-api-key-long-enough-value1", "second-api-key-2-long-enough-value"),
            # auth_kind is optional on update: it is inferred from the existing auth,
            # never silently reset to webhook.
            ("telegram", "TelegramSecretFirst1LongEnoughValue", "TelegramSecretSecond2LongEnoughValue"),
        ],
        ids=["webhook", "telegram"],
    )
    def test_an_update_replaces_the_secret_and_keeps_the_kind(
        self, auth_client, default_org, auth_kind, first_text, second_text
    ):
        first_secret = _make_secret(default_org, first_text)
        payload = {"path": "auth-update-path", "auth_secret_id": first_secret.id}
        if auth_kind:
            payload["auth_kind"] = auth_kind
        create = _create_trigger(auth_client, payload)
        assert create.status_code == 201, create.json()
        second_secret = _make_secret(default_org, second_text)

        update = auth_client.patch(
            _trigger_detail(create.json()["id"]),
            {"auth_secret_id": second_secret.id},
            format="json",
        )

        assert update.status_code == 200, update.json()
        assert update.json()["auth"] == {
            "kind": auth_kind or "webhook",
            "secret_id": second_secret.id,
            "secret_tail": second_secret.tail,
        }
        assert WebhookTriggerAuth.objects.get(trigger_id=create.json()["id"]).secret_id == (
            second_secret.id
        )

    @pytest.mark.parametrize(
        "secret_text",
        ["TelegramShort1", "has a space! but is long enough to pass the length check"],
        ids=["too-short", "disallowed-characters"],
    )
    def test_an_unusable_telegram_secret_is_refused(self, auth_client, default_org, secret_text):
        secret = _make_secret(default_org, secret_text)

        response = _create_trigger(
            auth_client,
            {"path": "auth-telegram-bad-path", "auth_secret_id": secret.id, "auth_kind": "telegram"},
        )

        assert response.status_code == 400, response.json()
        assert not WebhookTriggerAuth.objects.filter(trigger__path="auth-telegram-bad-path").exists()

    def test_a_create_refused_on_its_auth_leaves_no_trigger_behind(
        self, auth_client, default_org
    ):
        """A webhook secret shorter than the 32-character minimum is refused, and the
        trigger row written before the auth check is rolled back with it."""
        secret = _make_secret(default_org, "too-short")

        response = _create_trigger(
            auth_client,
            {"path": "refused-auth-create-path", "auth_kind": "webhook", "auth_secret_id": secret.id},
        )

        assert response.status_code == 400, response.json()
        assert not WebhookTrigger.all_objects.filter(path="refused-auth-create-path").exists()

    def test_an_explicit_kind_conflicting_with_the_existing_auth_is_refused(
        self, auth_client, default_org
    ):
        first_secret = _make_secret(default_org, "TelegramSecretConflict1LongEnoughValue")
        create = _create_trigger(
            auth_client,
            {"path": "auth-kind-conflict-path", "auth_secret_id": first_secret.id, "auth_kind": "telegram"},
        )
        assert create.status_code == 201, create.json()
        webhook_secret = _make_secret(default_org, "webhook-secret-that-is-long-enough-123")

        response = auth_client.patch(
            _trigger_detail(create.json()["id"]),
            {"auth_secret_id": webhook_secret.id, "auth_kind": "webhook"},
            format="json",
        )

        assert response.status_code == 400, response.json()
        assert WebhookTriggerAuth.objects.get(trigger_id=create.json()["id"]).secret_id == (
            first_secret.id
        )

    @pytest.mark.parametrize(
        ("node_type", "auth_kind", "secret_text"),
        [
            # Telegram never sends EPICSTAFF_API_KEY: this would leave it unauthenticated.
            ("telegram", "webhook", "should-not-be-applied-webhook-kind"),
            ("webhook", "telegram", "ShouldNotBeAppliedTelegramKind1234"),
        ],
    )
    def test_an_auth_kind_the_attached_node_cannot_send_is_refused(
        self, auth_client, graph: Graph, default_org, mock_telegram_service, node_type, auth_kind, secret_text
    ):
        trigger = _trigger(default_org, "kind-mismatch-path")
        route, payload, _model = NODE_TYPES[node_type]
        node_create = auth_client.post(
            reverse(f"{route}-list"), payload("Mismatch Node", graph, trigger.id), format="json"
        )
        assert node_create.status_code == 201, node_create.json()
        secret = _make_secret(default_org, secret_text)

        response = auth_client.patch(
            _trigger_detail(trigger),
            {"auth_secret_id": secret.id, "auth_kind": auth_kind},
            format="json",
        )

        assert response.status_code == 400, response.json()
        assert not WebhookTriggerAuth.objects.filter(trigger=trigger, secret=secret).exists()

    def test_a_failed_telegram_registration_keeps_the_new_secret_and_warns(
        self, auth_client, graph: Graph, default_org, mock_telegram_service
    ):
        """Registration runs after the new secret is committed. A Telegram failure
        must not roll it back, and the client is told to retry via
        `telegram_registration_warning` on a 200, not a 500."""
        from tables.exceptions import RegisterTelegramTriggerError

        first_secret = _make_secret(default_org, "FirstTelegramSecret1LongEnoughValue")
        create = _create_trigger(
            auth_client,
            {
                "path": "auth-telegram-resync-failure-path",
                "auth_secret_id": first_secret.id,
                "auth_kind": "telegram",
            },
        )
        assert create.status_code == 201, create.json()
        trigger_id = create.json()["id"]
        node_create = auth_client.post(
            reverse("telegramtriggernode-list"),
            _telegram_node_payload("Resync Failure Node", graph, trigger_id),
            format="json",
        )
        assert node_create.status_code == 201, node_create.json()
        second_secret = _make_secret(default_org, "SecondTelegramSecret2LongEnoughValue")

        mock_telegram_service.side_effect = RegisterTelegramTriggerError(
            "Telegram did not answer.", status_code=502
        )
        update = auth_client.patch(
            _trigger_detail(trigger_id), {"auth_secret_id": second_secret.id}, format="json"
        )

        assert update.status_code == 200, update.json()
        assert update.json()["auth"]["secret_tail"] == second_secret.tail
        assert update.json()["telegram_registration_warning"]
        assert WebhookTriggerAuth.objects.get(trigger_id=trigger_id).secret_id == second_secret.id

    def test_webhook_auth_needs_no_public_https(
        self, auth_client, default_org, server_without_public_https
    ):
        """A plain webhook needs no public address: that is local development."""
        secret = _make_secret(default_org, "webhook-kind-no-https-allowed-value1")

        response = _create_trigger(
            auth_client,
            {"path": "auth-webhook-no-https-path", "auth_secret_id": secret.id, "auth_kind": "webhook"},
        )

        assert response.status_code == 201, response.json()
        assert response.json()["auth"]["kind"] == "webhook"


# ---------------------------------------------------------------------------
# RBAC
# ---------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("resource_type", "expected_status"),
    [("flows", 403), ("webhooks", 201)],
)
def test_trigger_writes_are_gated_by_the_webhooks_permission(
    default_org, django_user_model, resource_type, expected_status
):
    """The view is gated by the dedicated `webhooks` resource, not `flows`."""
    role = Role.objects.create(name=f"Only {resource_type}", org=default_org, is_built_in=False)
    RolePermission.objects.create(role=role, resource_type=resource_type, permissions=31)
    user = django_user_model.objects.create_user(
        email=f"webhook-rbac-{resource_type}@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=default_org, role=role)
    client = APIClient()
    client.force_authenticate(user=user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(default_org.id))

    response = _create_trigger(client, {"path": f"{resource_type}-only"})

    assert response.status_code == expected_status, response.content
