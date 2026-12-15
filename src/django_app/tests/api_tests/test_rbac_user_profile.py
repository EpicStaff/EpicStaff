"""/api/profile/: the signed-in user's own profile, avatar, password change and guided tours."""

import io
import json
from datetime import timedelta
from unittest.mock import ANY
from urllib.parse import quote

import pytest
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from PIL import Image
from rest_framework import status
from rest_framework.test import APIClient
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken
from rest_framework_simplejwt.tokens import RefreshToken

from rbac.identity.refresh_cookie import refresh_cookie_name
from rbac.models import Organization, OrganizationUser, Role
from rbac.models.enums import BuiltInRole
from rbac.signals import profile_updated
from tables.models import UserTourProgress

from tests.error_envelope import error_codes

PROFILE_URL = "/api/profile/"
AVATAR_URL = "/api/profile/avatar/"
REQUEST_URL = "/api/profile/password-change/request/"
CONFIRM_URL = "/api/profile/password-change/confirm/"

pytestmark = pytest.mark.usefixtures("pin_throttle_clock")


def tour_url(tour_key: str) -> str:
    return f"/api/profile/tours/{quote(tour_key, safe='')}/complete/"


QUICK_START_TOUR_URL = tour_url("quick-start")


@pytest.fixture
def role_member(db):
    return Role.objects.get(name=BuiltInRole.MEMBER, is_built_in=True, org__isnull=True)


@pytest.fixture
def org_acme(db):
    return Organization.objects.create(name="Profile Acme")


@pytest.fixture
def member_acme(django_user_model, org_acme, role_member):
    user = django_user_model.objects.create_user(email="profile-member@x.com", password="StrongPass123!")
    OrganizationUser.objects.create(user=user, org=org_acme, role=role_member)
    return user


@pytest.fixture
def orphan_user(django_user_model):
    """A user with no organization memberships at all."""
    return django_user_model.objects.create_user(email="orphan@x.test", password="StrongPass123!")


@pytest.fixture
def tmp_media_root(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    return tmp_path


def client_for(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _image(format_name: str, size=(64, 64)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, (200, 100, 50)).save(buffer, format=format_name)
    return buffer.getvalue()


def _png_upload(name="a.png", content=None):
    return SimpleUploadedFile(name, content if content is not None else _image("PNG"), content_type="image/png")


# ---- Who may call it ----


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("method", "url", "body", "format_name"),
    [
        ("get", PROFILE_URL, None, None),
        ("patch", PROFILE_URL, {"display_name": "X"}, "json"),
        ("post", AVATAR_URL, "avatar", "multipart"),
        ("post", CONFIRM_URL, {"ticket": "x", "new_password": "y"}, "json"),
        ("post", QUICK_START_TOUR_URL, None, None),
    ],
    ids=[
        "get",
        "patch",
        "upload-avatar",
        "password-change-confirm",
        "complete-tour",
    ],
)
def test_an_env_api_key_has_no_profile(issue_api_key, tmp_media_root, method, url, body, format_name):
    """An env-seeded key belongs to no user, so there is no profile to read or change."""
    raw, _ = issue_api_key(user=None)
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=raw)
    data = {"avatar": _png_upload()} if body == "avatar" else body

    response = getattr(client, method)(url, data, format=format_name) if data else getattr(client, method)(url)

    assert response.status_code == status.HTTP_403_FORBIDDEN


# ---- Reading ----


@pytest.mark.django_db
def test_profile_lists_the_users_active_memberships_oldest_first(member_acme, org_acme, role_member):
    newer = Organization.objects.create(name="ProfileTestOrgB")
    inactive = Organization.objects.create(name="ProfileTestOrgC")
    OrganizationUser.objects.create(user=member_acme, org=newer, role=role_member)
    OrganizationUser.objects.create(user=member_acme, org=inactive, role=role_member)
    inactive.is_active = False
    inactive.save(update_fields=["is_active"])
    Organization.objects.create(name="Someone Elses Org")

    body = client_for(member_acme).get(PROFILE_URL).json()

    assert (body["id"], body["email"], body["is_superadmin"], body["is_active"]) == (
        member_acme.id, member_acme.email, False, True,
    )
    assert [m["organization"]["id"] for m in body["memberships"]] == [org_acme.id, newer.id]
    assert {m["role"]["name"] for m in body["memberships"]} == {role_member.name}
    joined = [m["joined_at"] for m in body["memberships"]]
    assert joined == sorted(joined)


@pytest.mark.django_db
def test_a_superadmin_is_shown_every_active_org_as_superadmin(superadmin_client):
    org = Organization.objects.create(name="Shape Co")
    Organization.objects.create(name="Inactive Co", is_active=False)

    memberships = superadmin_client.get(PROFILE_URL).json()["memberships"]

    active_ids = set(Organization.objects.filter(is_active=True).values_list("id", flat=True))
    assert {m["organization"]["id"] for m in memberships} == active_ids
    entry = next(m for m in memberships if m["organization"]["id"] == org.id)
    assert entry == {
        **entry,
        "organization": {"id": org.id, "name": "Shape Co", "is_active": True},
        "id": None,
        "joined_at": None,
    }
    assert {m["role"]["name"] for m in memberships} == {BuiltInRole.SUPERADMIN}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("caller", "header_org", "expected"),
    [
        ("member", None, None),
        ("member", "default", {"role": "Org Admin"}),
        # Not a member: the profile is the frontend's boot call, so it soft-fails instead of 403.
        ("member", "other", None),
        ("superadmin", "default", {"is_superadmin": True}),
    ],
    ids=["no-header", "member-org", "foreign-org", "superadmin"],
)
def test_profile_reports_the_active_orgs_permissions(
    api_client, jwt_tokens, superadmin_jwt_tokens, regular_user, default_org, caller, header_org, expected
):
    tokens = jwt_tokens if caller == "member" else superadmin_jwt_tokens
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
    headers = {}
    if header_org == "default":
        headers["HTTP_X_ORGANIZATION_ID"] = str(default_org.id)
    elif header_org == "other":
        headers["HTTP_X_ORGANIZATION_ID"] = str(Organization.objects.create(name="Other Inc").id)

    response = api_client.get(PROFILE_URL, **headers)

    assert response.status_code == 200
    body = response.json()
    if expected is None:
        assert (body["active_organization_id"], body["active_permissions"]) == (None, None)
    elif caller == "superadmin":
        assert body["active_organization_id"] == default_org.id
        assert body["active_permissions"]["is_superadmin"] is True
        assert body["active_permissions"]["permissions"] == "*"
    else:
        assert body["active_organization_id"] == default_org.id
        assert body["active_permissions"]["role"]["name"] == "Org Admin"
        assert "export" in body["active_permissions"]["permissions"]["flows"]


# ---- Editing ----


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"display_name": "Alice Doe"}, "Alice Doe"),
        ({"display_name": "  Padded  "}, "Padded"),
        ({"display_name": None}, None),
        # Only display_name is editable here; anything else is ignored.
        ({"display_name": "Updated", "is_superadmin": True, "email": "evil@x.test"}, "Updated"),
    ],
    ids=["set", "trimmed", "cleared", "other-fields-ignored"],
)
def test_patch_changes_only_the_display_name(member_acme, body, expected):
    member_acme.display_name = "Keep"
    member_acme.save(update_fields=["display_name"])

    response = client_for(member_acme).patch(PROFILE_URL, body, format="json")

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["display_name"] == expected
    member_acme.refresh_from_db()
    assert (member_acme.display_name, member_acme.email, member_acme.is_superadmin) == (
        expected, "profile-member@x.com", False,
    )


EMPTY_SHORTCUTS = {"custom": [], "overrides": {}}
SAVED_SHORTCUTS = {
    "custom": [{"action": "node.task", "keys": "Shift+KeyT"}, {"action": "node.agent", "keys": None}],
    "overrides": {"node.python": "Shift+KeyY", "node.llm": None},
}


def shortcuts(custom, overrides=None):
    return {"custom": custom, "overrides": {} if overrides is None else overrides}


def overrides(mapping):
    return shortcuts([], mapping)


def custom_entry(action="node.task", keys="Shift+KeyT"):
    return {"action": action, "keys": keys}


def subgraph_entry(params, keys="Shift+KeyG"):
    return custom_entry(action="node.subgraph", keys=keys) | {"params": params}


def save_shortcuts(user, value):
    user.custom_shortcuts = value
    user.save(update_fields=["custom_shortcuts"])


@pytest.mark.django_db
def test_patch_replaces_the_whole_shortcut_value(member_acme):
    save_shortcuts(
        member_acme,
        {
            "custom": [{"action": "editor.save", "keys": "Alt+KeyS"}, {"action": "node.task", "keys": "Shift+KeyT"}],
            "overrides": {"node.python": "Shift+KeyY"},
        },
    )
    replacement = {"custom": [{"action": "node.agent", "keys": None}], "overrides": {"node.llm": None}}

    response = client_for(member_acme).patch(PROFILE_URL, {"custom_shortcuts": replacement}, format="json")

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["custom_shortcuts"] == {
        "custom": [{"action": "node.agent", "keys": None}], "overrides": {"node.llm": None},
    }
    member_acme.refresh_from_db()
    assert member_acme.custom_shortcuts == {
        "custom": [{"action": "node.agent", "keys": None}], "overrides": {"node.llm": None},
    }


@pytest.mark.django_db
def test_patch_without_custom_shortcuts_keeps_them(member_acme):
    save_shortcuts(member_acme, SAVED_SHORTCUTS)

    response = client_for(member_acme).patch(PROFILE_URL, {"display_name": "Renamed"}, format="json")

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["custom_shortcuts"] == SAVED_SHORTCUTS
    member_acme.refresh_from_db()
    assert (member_acme.display_name, member_acme.custom_shortcuts) == ("Renamed", SAVED_SHORTCUTS)


@pytest.mark.django_db
def test_patch_does_not_change_preferences(member_acme):
    member_acme.preferences = {"general": {"display_timezone": "UTC"}}
    member_acme.save(update_fields=["preferences"])

    response = client_for(member_acme).patch(
        PROFILE_URL,
        {"display_name": "Renamed", "preferences": {"general": {"display_timezone": "Europe/Kyiv"}}},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["preferences"]["general"]["display_timezone"] == "UTC"
    member_acme.refresh_from_db()
    assert member_acme.preferences == {"general": {"display_timezone": "UTC"}}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "payload",
    [
        shortcuts([]),
        shortcuts([custom_entry(keys=None), custom_entry(keys="Shift+KeyT"), custom_entry(keys=None)]),
        shortcuts([custom_entry(keys=f"Shift+Key{index}") for index in range(100)]),
        shortcuts([subgraph_entry({"flowId": 12}, keys="Shift+KeyA"), subgraph_entry({"flowName": "Main flow"}, keys=None)]),
        shortcuts([custom_entry(keys="Shift+KeyA")], {"node.python": "Shift+KeyB", "node.llm": None}),
    ],
    ids=["empty", "null-keys-beside-a-chord", "entries-at-limit", "subgraph-params", "custom-and-overrides"],
)
def test_patch_accepts_custom_shortcuts_up_to_the_limits(member_acme, payload):
    response = client_for(member_acme).patch(PROFILE_URL, {"custom_shortcuts": payload}, format="json")

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["custom_shortcuts"] == payload
    member_acme.refresh_from_db()
    assert member_acme.custom_shortcuts == payload


@pytest.mark.django_db
@pytest.mark.parametrize(
    "payload",
    [
        None,
        {"node.agent": "Shift+KeyA"},
        {"custom": []},
        shortcuts([custom_entry() | {"extra": "x"}]),
        shortcuts([custom_entry(keys=None) for _ in range(101)]),
        shortcuts([custom_entry(keys="\u0000")]),
        shortcuts([custom_entry(action="node.agent"), custom_entry(action="node.task")]),
        shortcuts([subgraph_entry({f"param{index}": index for index in range(6)})]),
        shortcuts([subgraph_entry({"flowId": True})]),
        overrides({f"node.action{index}": None for index in range(101)}),
        shortcuts([custom_entry(keys="Shift+KeyY")], {"node.python": "Shift+KeyY"}),
    ],
    ids=[
        "null", "old-flat-map", "missing-overrides", "item-extra-key", "entries-over-limit", "nul-keys",
        "duplicate-keys", "params-over-limit", "param-true", "overrides-over-limit",
        "duplicate-chord-between-override-and-custom",
    ],
)
def test_patch_rejects_a_malformed_shortcut_value(member_acme, payload):
    save_shortcuts(member_acme, SAVED_SHORTCUTS)

    response = client_for(member_acme).patch(
        PROFILE_URL, json.dumps({"custom_shortcuts": payload}), content_type="application/json"
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["errors"][0]["code"] == "invalid"
    assert response.json()["errors"] == [
        {"code": "invalid", "detail": ANY, "attr": "custom_shortcuts", "context": None}
    ]
    member_acme.refresh_from_db()
    assert member_acme.custom_shortcuts == SAVED_SHORTCUTS


@pytest.mark.django_db
@pytest.mark.parametrize(
    "custom_shortcuts",
    [[], shortcuts([custom_entry(), custom_entry(action="node.agent")])],
    ids=["not-an-object", "duplicate-keys"],
)
def test_a_rejected_shortcut_patch_does_not_change_the_display_name(member_acme, custom_shortcuts):
    member_acme.display_name = "Keep"
    member_acme.custom_shortcuts = SAVED_SHORTCUTS
    member_acme.save(update_fields=["display_name", "custom_shortcuts"])

    response = client_for(member_acme).patch(
        PROFILE_URL, {"display_name": "New", "custom_shortcuts": custom_shortcuts}, format="json"
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    member_acme.refresh_from_db()
    assert (member_acme.display_name, member_acme.custom_shortcuts) == ("Keep", SAVED_SHORTCUTS)


@pytest.mark.django_db
def test_patch_sets_the_display_name_and_custom_shortcuts_together(member_acme):
    response = client_for(member_acme).patch(
        PROFILE_URL,
        {"display_name": "Renamed", "custom_shortcuts": SAVED_SHORTCUTS},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK
    assert (response.json()["display_name"], response.json()["custom_shortcuts"]) == (
        "Renamed", SAVED_SHORTCUTS,
    )
    member_acme.refresh_from_db()
    assert (member_acme.display_name, member_acme.custom_shortcuts) == ("Renamed", SAVED_SHORTCUTS)


@pytest.fixture
def profile_updated_receipts():
    receipts = []

    def record(sender, user, **kwargs):
        receipts.append(user.pk)

    profile_updated.connect(record, weak=False)
    yield receipts
    profile_updated.disconnect(record)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("body", "expected_signals"),
    [
        ({"custom_shortcuts": SAVED_SHORTCUTS}, 0),
        ({"display_name": "Renamed"}, 1),
        ({"display_name": "Renamed", "custom_shortcuts": SAVED_SHORTCUTS}, 1),
    ],
    ids=["shortcut-only", "display-name-only", "both"],
)
def test_only_a_display_name_change_announces_the_profile_not_a_shortcut_change(
    member_acme, profile_updated_receipts, body, expected_signals
):
    response = client_for(member_acme).patch(PROFILE_URL, body, format="json")

    assert response.status_code == status.HTTP_200_OK
    assert profile_updated_receipts == [member_acme.pk] * expected_signals


@pytest.mark.django_db
@pytest.mark.parametrize(
    "raw_body", ['["display_name"]'], ids=["list"]
)
def test_patch_rejects_a_body_that_is_not_an_object_before_reading_custom_shortcuts(member_acme, raw_body):
    member_acme.display_name = "Keep"
    member_acme.save(update_fields=["display_name"])

    response = client_for(member_acme).patch(PROFILE_URL, raw_body, content_type="application/json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["errors"][0]["code"] == "invalid"
    assert [error["attr"] for error in response.json()["errors"]] == [None]
    member_acme.refresh_from_db()
    assert (member_acme.display_name, member_acme.custom_shortcuts) == ("Keep", EMPTY_SHORTCUTS)


@pytest.mark.django_db
def test_avatar_upload_and_delete(member_acme, tmp_media_root):
    client = client_for(member_acme)
    upload = SimpleUploadedFile("a.jpg", _image("JPEG"), content_type="image/jpeg")

    uploaded = client.post(AVATAR_URL, {"avatar": upload}, format="multipart")
    assert uploaded.status_code == status.HTTP_200_OK
    assert uploaded.json()["avatar_url"] is not None

    deleted = client.delete(AVATAR_URL)
    assert deleted.status_code == status.HTTP_204_NO_CONTENT
    member_acme.refresh_from_db()
    assert not member_acme.avatar


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("upload", "code"),
    [
        (lambda: SimpleUploadedFile("a.gif", _image("GIF"), content_type="image/gif"), "invalid_avatar"),
        (lambda: _png_upload("evil.png", b"this is not a real image, just some text\n"), "invalid_avatar"),
        (lambda: _png_upload("big.png", _image("PNG", size=(512, 512))), "avatar_too_large"),
    ],
    ids=["gif", "text-disguised-as-png", "over-size-cap"],
)
def test_avatar_upload_rejects_anything_but_a_small_real_image(member_acme, settings, tmp_media_root, upload, code):
    settings.AVATAR_MAX_SIZE = 1024
    file = upload()

    response = client_for(member_acme).post(AVATAR_URL, {"avatar": file}, format="multipart")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["errors"][0]["code"] == code
    member_acme.refresh_from_db()
    assert not member_acme.avatar


# ---- Password change (request a ticket with the current password, then confirm) ----


def _ticket(client, password="StrongPass123!"):
    response = client.post(REQUEST_URL, {"current_password": password}, format="json")
    assert response.status_code == status.HTTP_200_OK
    assert response.json()["expires_in"] > 0
    return response.json()["ticket"]


@pytest.mark.django_db
def test_password_change_request_needs_the_current_password(member_acme):
    response = client_for(member_acme).post(REQUEST_URL, {"current_password": "WrongOne!"}, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert error_codes(response.json()) == ["invalid_current_password"]


@pytest.mark.django_db
def test_password_change_request_is_throttled(member_acme):
    cache.clear()
    client = client_for(member_acme)
    try:
        for _ in range(5):
            client.post(REQUEST_URL, {"current_password": "Bad!"}, format="json")

        response = client.post(REQUEST_URL, {"current_password": "Bad!"}, format="json")

        assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
        assert "Retry-After" in response.headers
    finally:
        cache.clear()


@pytest.mark.usefixtures("refresh_cookie_secure")
@pytest.mark.django_db
def test_password_change_sets_the_password_and_replaces_the_users_sessions_and_keys(
    member_acme, orphan_user, issue_api_key
):
    RefreshToken.for_user(member_acme)
    _, own_key = issue_api_key(user=member_acme)
    _, other_users_key = issue_api_key(user=orphan_user)
    _, system_key = issue_api_key(user=None)
    client = client_for(member_acme)

    response = client.post(CONFIRM_URL, {"ticket": _ticket(client), "new_password": "BrandNewPass456!"}, format="json")

    assert response.status_code == status.HTTP_200_OK
    # A fresh pair: access in the body, refresh only in the HttpOnly cookie.
    assert "refresh" not in response.json()
    assert response.cookies[refresh_cookie_name()]["httponly"]
    fresh = APIClient()
    fresh.credentials(HTTP_AUTHORIZATION=f"Bearer {response.json()['access']}")
    assert fresh.get(PROFILE_URL).status_code == status.HTTP_200_OK
    member_acme.refresh_from_db()
    assert member_acme.check_password("BrandNewPass456!")
    assert BlacklistedToken.objects.filter(token__user=member_acme).exists()
    for key in (own_key, other_users_key, system_key):
        key.refresh_from_db()
    assert own_key.revoked_at is not None
    assert (other_users_key.revoked_at, system_key.revoked_at) == (None, None)


@pytest.mark.django_db
@pytest.mark.parametrize("ticket_source", ["spent", "unknown", "another-users"])
def test_password_change_confirm_needs_the_callers_unspent_ticket(member_acme, orphan_user, ticket_source):
    client = client_for(member_acme)
    if ticket_source == "spent":
        ticket = _ticket(client)
        client.post(CONFIRM_URL, {"ticket": ticket, "new_password": "BrandNewPass456!"}, format="json")
    elif ticket_source == "unknown":
        ticket = "totally-bogus"
    else:
        ticket = _ticket(client_for(orphan_user))
    password_before = member_acme.__class__.objects.get(pk=member_acme.pk).password

    response = client.post(CONFIRM_URL, {"ticket": ticket, "new_password": "EvilTakeover123!"}, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["errors"][0]["code"] == "invalid_password_change_ticket"
    member_acme.refresh_from_db()
    assert member_acme.password == password_before


@pytest.mark.django_db
def test_password_change_confirm_rejects_a_weak_password_without_echoing_it(member_acme):
    client = client_for(member_acme)

    response = client.post(CONFIRM_URL, {"ticket": _ticket(client), "new_password": "123"}, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["errors"][0]["code"] == "invalid"
    password_errors = [error for error in response.json()["errors"] if error["attr"] == "new_password"]
    assert password_errors
    assert all("value" not in error for error in password_errors)
    member_acme.refresh_from_db()
    assert member_acme.check_password("StrongPass123!")


# ---- Guided tours ----


def _store_completed_tours(user, tour_keys):
    UserTourProgress.objects.bulk_create(
        [UserTourProgress(user=user, tour_key=tour_key, completed_at=timezone.now()) for tour_key in tour_keys]
    )


def _numbered_tour_keys(count):
    return [f"tour-{number}" for number in range(count)]


@pytest.mark.django_db
def test_completing_a_tour_records_it_and_returns_the_profile(member_acme):
    client = client_for(member_acme)
    updated_at_before = member_acme.updated_at

    response = client.post(QUICK_START_TOUR_URL)

    assert response.status_code == status.HTTP_200_OK
    assert (response.json()["id"], response.json()["completed_tours"]) == (member_acme.id, ["quick-start"])
    assert client.get(PROFILE_URL).json()["completed_tours"] == ["quick-start"]
    member_acme.refresh_from_db()
    # Finishing a tour is not a profile edit.
    assert member_acme.updated_at == updated_at_before


@pytest.mark.django_db
def test_completing_a_tour_again_keeps_the_first_completion_time(member_acme):
    earlier = timezone.now() - timedelta(days=30)
    UserTourProgress.objects.create(user=member_acme, tour_key="quick-start", completed_at=earlier)

    response = client_for(member_acme).post(QUICK_START_TOUR_URL)

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["completed_tours"] == ["quick-start"]
    stored = UserTourProgress.objects.filter(user=member_acme).values_list("tour_key", "completed_at")
    assert list(stored) == [("quick-start", earlier)]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "tour_key",
    ["a" * 64, "flows-v2"],
    ids=["64-characters", "hyphenated-letters-and-digits"],
)
def test_a_well_formed_tour_key_is_accepted(member_acme, tour_key):
    response = client_for(member_acme).post(tour_url(tour_key))

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["completed_tours"] == [tour_key]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "tour_key",
    ["Quick", "a" * 65, "a--b", "-quick", "quick_start", "тур", "quick-start\n"],
    ids=["uppercase", "65-characters", "double-hyphen", "leading-hyphen", "underscore", "cyrillic", "trailing-newline"],
)
def test_a_malformed_tour_key_is_rejected_and_nothing_is_stored(member_acme, tour_key):
    response = client_for(member_acme).post(tour_url(tour_key))

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    body = response.json()
    assert body["errors"][0]["code"] == "invalid"
    assert [error["attr"] for error in body["errors"]] == ["tour_key"]
    assert tour_key not in response.content.decode()
    assert not UserTourProgress.objects.filter(user=member_acme).exists()


@pytest.mark.django_db
def test_the_fiftieth_tour_is_accepted(member_acme):
    _store_completed_tours(member_acme, _numbered_tour_keys(49))

    response = client_for(member_acme).post(tour_url("the-last-one"))

    assert response.status_code == status.HTTP_200_OK
    assert len(response.json()["completed_tours"]) == 50
    assert "the-last-one" in response.json()["completed_tours"]


@pytest.mark.django_db
def test_a_new_tour_beyond_fifty_is_rejected_and_nothing_is_stored(member_acme):
    _store_completed_tours(member_acme, _numbered_tour_keys(50))

    response = client_for(member_acme).post(tour_url("one-too-many"))

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["errors"][0]["code"] == "tour_limit_exceeded"
    assert UserTourProgress.objects.filter(user=member_acme).count() == 50
    assert not UserTourProgress.objects.filter(user=member_acme, tour_key="one-too-many").exists()


@pytest.mark.django_db
def test_completing_an_already_completed_tour_at_the_limit_still_succeeds(member_acme):
    _store_completed_tours(member_acme, _numbered_tour_keys(50))

    response = client_for(member_acme).post(tour_url("tour-7"))

    assert response.status_code == status.HTTP_200_OK
    assert UserTourProgress.objects.filter(user=member_acme).count() == 50


@pytest.mark.django_db
def test_the_limit_counts_only_the_callers_own_tours(member_acme, orphan_user):
    _store_completed_tours(orphan_user, _numbered_tour_keys(50))

    response = client_for(member_acme).post(QUICK_START_TOUR_URL)

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["completed_tours"] == ["quick-start"]


@pytest.mark.django_db
def test_completing_a_tour_neither_changes_nor_shows_another_users_tours(member_acme, orphan_user):
    earlier = timezone.now() - timedelta(days=30)
    UserTourProgress.objects.create(user=orphan_user, tour_key="quick-start", completed_at=earlier)
    UserTourProgress.objects.create(user=orphan_user, tour_key="flows", completed_at=earlier)

    response = client_for(member_acme).post(QUICK_START_TOUR_URL)

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["completed_tours"] == ["quick-start"]
    others = UserTourProgress.objects.filter(user=orphan_user).order_by("tour_key")
    assert list(others.values_list("tour_key", "completed_at")) == [("flows", earlier), ("quick-start", earlier)]
