"""REALTIME_ENABLED switches the voice feature: off, none of its routes is mounted, while the
voice data and the grants on it stay, and a secret a voice config uses is still in use."""

import pytest
from django.test import override_settings
from django.urls import Resolver404, resolve
from rbac.models import Role, RolePermission
from rbac.models.enums import Permission
from realtime.models import OpenAIRealtimeConfig
from tables.services.secrets import secret_service
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.realtime_flag import realtime_switched

pytestmark = pytest.mark.django_db

VOICE_ROUTES = [
    "/api/init-realtime/",
    "/api/realtime-voices/",
    "/api/realtime-models/",
    "/api/twilio/configure-webhook/",
    "/api/realtime-agent-definitions/",
    "/api/realtime-agent-definitions/1/",
    "/api/realtime-agent-chats/",
    "/api/realtime-agent-chats/end/",
    "/api/realtime-session-items/",
    "/api/conversation-recordings/",
    "/api/openai-realtime-configs/",
    "/api/elevenlabs-realtime-configs/",
    "/api/gemini-realtime-configs/",
    "/api/realtime-channels/",
    "/api/realtime-channels/lookup-by-token/",
    "/api/twilio-channels/",
]


def _is_mounted(path: str) -> bool:
    try:
        resolve(path)
    except Resolver404:
        return False
    return True


@pytest.mark.parametrize("path", VOICE_ROUTES)
def test_with_realtime_off_no_voice_route_is_mounted(superadmin_in_acme, path):
    with realtime_switched(False):
        mounted = _is_mounted(path)
        response = superadmin_in_acme.get(path)

    # Not mounted means 404 for every method, not only the GET asked here.
    assert not mounted
    assert response.status_code == 404


def test_with_realtime_on_the_voice_routes_answer(superadmin_in_acme):
    with realtime_switched(True):
        response = superadmin_in_acme.get("/api/realtime-agent-definitions/")

    assert response.status_code == 200, response.content


def test_with_realtime_off_a_role_written_back_keeps_its_voice_grant(client_as, admin_acme, acme):
    role = Role.objects.create(name="Voice operator", org=acme, is_built_in=False)
    RolePermission.objects.create(
        role=role, resource_type="flows", permissions=int(Permission.READ)
    )
    RolePermission.objects.create(
        role=role, resource_type="voice", permissions=int(Permission.READ | Permission.UPDATE)
    )
    client = client_as(admin_acme)

    with override_settings(REALTIME_ENABLED=False):
        read = client.get(f"/api/admin/roles/{role.pk}/")
        written = client.patch(
            f"/api/admin/roles/{role.pk}/",
            {"permissions": read.json()["permissions"]},
            format="json",
        )

    assert written.status_code == 200, written.content
    assert RolePermission.objects.get(role=role, resource_type="voice").permissions == int(
        Permission.READ | Permission.UPDATE
    )


def test_with_realtime_off_a_secret_a_voice_config_uses_stays_in_use(client_as, admin_acme, acme):
    def secret_used_by_a_voice_config(name):
        secret = secret_service.create(text="sk-voice", org=acme, name=name)
        config = OpenAIRealtimeConfig.objects.create(
            org=acme, custom_name=f"{name} voice", api_key_secret=secret
        )
        return secret, config

    while_on, _ = secret_used_by_a_voice_config("VOICE_KEY_ON")
    while_off, config_off = secret_used_by_a_voice_config("VOICE_KEY_OFF")
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

    with override_settings(REALTIME_ENABLED=True):
        deleted_while_on = client.delete(f"/api/secrets/{while_on.pk}/")
    with override_settings(REALTIME_ENABLED=False):
        usage_while_off = client.get(f"/api/secrets/{while_off.pk}/usage/")
        deleted_while_off = client.delete(f"/api/secrets/{while_off.pk}/")

    assert usage_while_off.status_code == 200, usage_while_off.content
    used_by = [
        item for category in usage_while_off.data["categories"] for item in category["items"]
    ]
    assert used_by == [
        {"id": config_off.pk, "name": "VOICE_KEY_OFF voice", "type": "openai_realtime_config"}
    ]
    assert deleted_while_off.status_code == deleted_while_on.status_code
