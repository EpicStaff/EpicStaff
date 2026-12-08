import pytest
from django.test import override_settings
from django.urls import reverse
from rest_framework import status

from rbac.models.enums import BuiltInRole, Permission
from rbac.models.role import Role, RolePermission


@pytest.mark.django_db
@pytest.mark.parametrize("chat_enabled", [True, False])
def test_catalog_endpoint_lists_chats_only_when_chat_is_enabled(auth_client, chat_enabled):
    with override_settings(CHAT_ENABLED=chat_enabled):
        response = auth_client.get(reverse("permissions_catalog"))

    assert response.status_code == status.HTTP_200_OK, response.content
    chats = [item for item in response.data["resource_types"] if item["code"] == "chats"]
    if chat_enabled:
        assert chats[0]["applicable_actions"] == ["create", "read", "update", "delete", "use"]
        assert chats[0]["group"] == "workspace"
    else:
        assert chats == []


@pytest.mark.django_db
def test_builtin_roles_grant_chats():
    admin = Role.objects.get(name=BuiltInRole.ORG_ADMIN, org__isnull=True)
    member = Role.objects.get(name=BuiltInRole.MEMBER, org__isnull=True)
    viewer = Role.objects.get(name=BuiltInRole.VIEWER, org__isnull=True)

    admin_mask = RolePermission.objects.get(role=admin, resource_type="chats").permissions
    member_mask = RolePermission.objects.get(role=member, resource_type="chats").permissions
    assert admin_mask & Permission.USE and admin_mask & Permission.DELETE
    assert member_mask == Permission.READ | Permission.USE
    assert not RolePermission.objects.filter(role=viewer, resource_type="chats").exists()
