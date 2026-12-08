"""PATCH /api/profile/preferences/<section>/ and the `preferences` of GET /api/profile/."""

import threading
import time

import pytest
from django.db import connection, transaction
from drf_spectacular.generators import SchemaGenerator
from rest_framework import status
from rest_framework.test import APIClient

from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from rbac.profile.preferences.sections import (
    FlowEditorPreferencesSerializer,
    preference_sections,
    register_preference_section,
)
from rbac.profile.preferences.service import UserPreferencesService
from src.shared.models import UserAction
from tables.models.audit_filter_preset_models import AuditFilterPreset, AuditPresetDomain
from tables.models.flow_filter_preset_models import FlowFilterPreset
from tables.models.tool_filter_preset_models import ToolFilterPreset
from tables.serializers.profile_preference_serializers import CodePreferencesSerializer
from tests.error_envelope import details_by_attr
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

PROFILE_URL = "/api/profile/"

SECTION_ORDER = ["general", "flow_editor", "code", "lists"]

GENERAL_DEFAULTS = {
    "display_timezone": None,
    "chat_send_key": "enter",
}

FLOW_EDITOR_DEFAULTS = {
    "arrow_colors": True,
    "show_inputs_outputs": False,
    "edge_style": "orthogonal",
    "always_show_node_numbers": False,
    "highlight_unused_nodes": False,
    "show_minimap": True,
    "on_open": "fit",
}

CODE_DEFAULTS = {
    "python_template": None,
    "editor_font_size": None,
    "editor_word_wrap": True,
}

LISTS_DEFAULTS = {
    "page_size": None,
    "flow_preset_id": {},
    "tool_preset_id": {},
    "audit_sessions_preset_id": {},
    "audit_user_actions_preset_id": {},
}

# Sections and keys the app no longer has. A user may still have them stored.
REMOVED_SECTIONS = ["ai", "agents", "knowledge", "voice"]


def section_url(section: str) -> str:
    return f"/api/profile/preferences/{section}/"


@pytest.fixture
def member_client(client_as, member_only):
    return client_as(member_only)


@pytest.fixture
def member_of_both(member_only, beta, role_member):
    OrganizationUser.objects.create(user=member_only, org=beta, role=role_member)
    return member_only


# ---- Reading ----


@pytest.mark.django_db
def test_profile_returns_default_preferences(member_client):
    response = member_client.get(PROFILE_URL)

    assert response.status_code == status.HTTP_200_OK
    preferences = response.json()["preferences"]
    assert list(preferences) == SECTION_ORDER
    assert preferences["general"] == GENERAL_DEFAULTS
    assert preferences["flow_editor"] == FLOW_EDITOR_DEFAULTS
    assert preferences["code"] == CODE_DEFAULTS
    assert preferences["lists"] == LISTS_DEFAULTS


@pytest.mark.django_db
def test_profile_shows_stored_values_over_the_defaults(member_client, member_only):
    member_only.preferences = {"flow_editor": {"show_minimap": False}}
    member_only.save(update_fields=["preferences"])

    response = member_client.get(PROFILE_URL)

    assert response.json()["preferences"]["flow_editor"] == {
        **FLOW_EDITOR_DEFAULTS,
        "show_minimap": False,
    }


@pytest.mark.django_db
def test_removed_preferences_still_stored_are_not_returned_and_do_not_block_a_save(
    member_client, member_only
):
    member_only.preferences = {
        "general": {"display_timezone": "UTC", "default_timezone": "Asia/Tokyo"},
        "ai": {"temperature": 0.5, "agent_llm_config_id": {"1": 2}},
        "agents": {"max_iter": 10},
        "knowledge": {"chunk_size": 500},
        "voice": {"provider": "openai"},
        "code": {
            "python_template": "def main():\n    return 1\n",
            "mcp_timeout": 30,
            "mcp_init_timeout": 10,
            "editor_font_size": 14,
        },
    }
    member_only.save(update_fields=["preferences"])

    read = member_client.get(PROFILE_URL)
    general_save = member_client.patch(
        section_url("general"), {"display_timezone": "Europe/Kyiv"}, format="json"
    )
    code_save = member_client.patch(section_url("code"), {"editor_word_wrap": False}, format="json")

    preferences = read.json()["preferences"]
    assert list(preferences) == SECTION_ORDER
    assert preferences["general"] == {**GENERAL_DEFAULTS, "display_timezone": "UTC"}
    assert preferences["code"] == {
        **CODE_DEFAULTS,
        "python_template": "def main():\n    return 1\n",
        "editor_font_size": 14,
    }
    assert general_save.status_code == status.HTTP_200_OK
    assert general_save.json() == {**GENERAL_DEFAULTS, "display_timezone": "Europe/Kyiv"}
    assert code_save.status_code == status.HTTP_200_OK
    assert code_save.json() == {
        "python_template": "def main():\n    return 1\n",
        "editor_font_size": 14,
        "editor_word_wrap": False,
    }


# ---- Changing a section ----


@pytest.mark.django_db
def test_patch_section_saves_and_returns_effective(member_client, member_only):
    response = member_client.patch(
        section_url("flow_editor"), {"edge_style": "adaptive-curve"}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["edge_style"] == "adaptive-curve"
    assert response.json()["arrow_colors"] is True
    member_only.refresh_from_db()
    assert member_only.preferences == {"flow_editor": {"edge_style": "adaptive-curve"}}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "body",
    [
        {"edge_style": "zigzag"},
        {"nope": 1},
        {"edge_style": "adaptive-curve", "nope": 1},
    ],
    ids=["bad-edge-style", "unknown-key", "valid-plus-unknown-key"],
)
def test_patch_rejects_unknown_key_and_bad_value(member_client, member_only, body):
    response = member_client.patch(section_url("flow_editor"), body, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    member_only.refresh_from_db()
    assert member_only.preferences == {}


# A client built against an older API still sends these keys; they must not be stored.
@pytest.mark.django_db
@pytest.mark.parametrize(
    ("section", "key", "value"),
    [
        ("general", "default_timezone", "Asia/Tokyo"),
        ("code", "mcp_timeout", 30),
        ("code", "mcp_init_timeout", 10),
    ],
)
def test_patch_rejects_a_removed_preference(member_client, member_only, section, key, value):
    response = member_client.patch(section_url(section), {key: value}, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert [error["attr"] for error in response.json()["errors"]] == [key]
    member_only.refresh_from_db()
    assert member_only.preferences == {}


@pytest.mark.django_db
def test_patch_rejects_a_body_that_is_not_an_object(member_client, member_only):
    response = member_client.patch(section_url("flow_editor"), "42", content_type="application/json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    member_only.refresh_from_db()
    assert member_only.preferences == {}


@pytest.mark.django_db
@pytest.mark.parametrize("section", ["nope", *REMOVED_SECTIONS])
def test_patch_unknown_section_is_404(member_client, member_only, section):
    response = member_client.patch(section_url(section), {"temperature": 0.5}, format="json")

    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert response.json()["errors"][0]["code"] == "preference_section_not_found"
    member_only.refresh_from_db()
    assert member_only.preferences == {}


# ---- Section registry ----


def test_register_preference_section_keeps_the_section_already_registered():
    with pytest.raises(ValueError, match="code is already registered"):
        register_preference_section("code", FlowEditorPreferencesSerializer)

    assert preference_sections()["code"] is CodePreferencesSerializer


def test_register_preference_section_rejects_a_name_outside_the_order():
    with pytest.raises(ValueError, match="theme is not in PREFERENCE_SECTION_ORDER"):
        register_preference_section("theme", FlowEditorPreferencesSerializer)

    assert "theme" not in preference_sections()


@pytest.mark.django_db
def test_openapi_schema_documents_every_section_in_order():
    schema = SchemaGenerator().get_schema(request=None, public=True)

    preferences_component = schema["components"]["schemas"]["ProfilePreferences"]
    assert list(preferences_component["properties"]) == SECTION_ORDER
    section_parameter = next(
        parameter
        for parameter in schema["paths"]["/api/profile/preferences/{section}/"]["patch"]["parameters"]
        if parameter["name"] == "section"
    )
    # drf-spectacular sorts a parameter's enum by name.
    assert section_parameter["schema"]["enum"] == ["code", "flow_editor", "general", "lists"]
    # The frontend is written against this enum name.
    components = schema["components"]["schemas"]
    send_key_property = components["GeneralPreferences"]["properties"]["chat_send_key"]
    send_key_refs = [send_key_property.get("$ref")] + [
        option.get("$ref") for option in send_key_property.get("allOf", [])
    ]
    assert "#/components/schemas/ChatSendKeyEnum" in send_key_refs
    assert components["ChatSendKeyEnum"]["enum"] == ["enter", "ctrl_enter"]


@pytest.mark.django_db
def test_patch_normalises_kiev(member_client, member_only):
    response = member_client.patch(
        section_url("general"), {"display_timezone": "Europe/Kiev"}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json() == {**GENERAL_DEFAULTS, "display_timezone": "Europe/Kyiv"}
    member_only.refresh_from_db()
    assert member_only.preferences == {"general": {"display_timezone": "Europe/Kyiv"}}


@pytest.mark.django_db
@pytest.mark.parametrize("zone", ["Mars/Base", "europe/kyiv"], ids=["unknown", "wrong-case"])
def test_patch_rejects_an_unknown_timezone(member_client, member_only, zone):
    response = member_client.patch(section_url("general"), {"display_timezone": zone}, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    member_only.refresh_from_db()
    assert member_only.preferences == {}


@pytest.mark.django_db
def test_patch_null_timezone_follows_the_browser_again(member_client, member_only):
    member_only.preferences = {"general": {"display_timezone": "UTC"}}
    member_only.save(update_fields=["preferences"])

    response = member_client.patch(section_url("general"), {"display_timezone": None}, format="json")

    assert response.status_code == status.HTTP_200_OK
    assert response.json() == GENERAL_DEFAULTS


@pytest.mark.django_db
def test_patch_section_leaves_other_sections(member_client, member_only):
    first = member_client.patch(section_url("general"), {"display_timezone": "UTC"}, format="json")
    second = member_client.patch(section_url("flow_editor"), {"show_minimap": False}, format="json")

    assert (first.status_code, second.status_code) == (status.HTTP_200_OK, status.HTTP_200_OK)
    member_only.refresh_from_db()
    assert member_only.preferences == {
        "general": {"display_timezone": "UTC"},
        "flow_editor": {"show_minimap": False},
    }


@pytest.mark.django_db
def test_patch_keeps_the_other_keys_of_the_section(member_client, member_only):
    member_client.patch(section_url("flow_editor"), {"show_minimap": False}, format="json")
    response = member_client.patch(section_url("flow_editor"), {"on_open": "restore"}, format="json")

    assert response.json() == {**FLOW_EDITOR_DEFAULTS, "show_minimap": False, "on_open": "restore"}
    member_only.refresh_from_db()
    assert member_only.preferences == {"flow_editor": {"show_minimap": False, "on_open": "restore"}}


@pytest.mark.django_db
def test_patch_does_not_touch_the_profile_updated_at(member_client, member_only):
    updated_at_before = member_only.updated_at

    member_client.patch(section_url("general"), {"display_timezone": "UTC"}, format="json")

    member_only.refresh_from_db()
    assert member_only.updated_at == updated_at_before


def _wait_until_another_connection_waits_for_a_lock(timeout_seconds: float = 10.0) -> None:
    with connection.cursor() as cursor:
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            cursor.execute(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                "AND wait_event_type = 'Lock' AND pid <> pg_backend_pid()"
            )
            if cursor.fetchone()[0]:
                return
            time.sleep(0.05)
    pytest.fail("The second save never waited for the first one's lock.")


@pytest.mark.django_db(transaction=True)
def test_patch_sections_concurrently_keeps_both(django_user_model):
    user = django_user_model.objects.create_user(email="two-tabs@x.test", password="StrongPass123!")
    other_tab_user = django_user_model.objects.get(pk=user.pk)
    service = UserPreferencesService()
    other_tab_errors = []

    def save_in_other_tab():
        try:
            service.patch_section(
                other_tab_user, "flow_editor", {"edge_style": "adaptive-curve"}, lambda: None
            )
        except Exception as error:  # noqa: BLE001 - re-raised on the test thread below
            other_tab_errors.append(error)
        finally:
            connection.close()

    other_tab = threading.Thread(target=save_in_other_tab)
    # The first tab's save stays uncommitted until the second tab's save is blocked on
    # it, so the second one starts while the first one is still in flight.
    with transaction.atomic():
        service.patch_section(user, "general", {"display_timezone": "UTC"}, lambda: None)
        other_tab.start()
        _wait_until_another_connection_waits_for_a_lock()
    other_tab.join(timeout=10)

    assert not other_tab.is_alive()
    assert other_tab_errors == []
    user.refresh_from_db()
    assert user.preferences == {
        "general": {"display_timezone": "UTC"},
        "flow_editor": {"edge_style": "adaptive-curve"},
    }


# ---- Who may change them, and what gets recorded ----


@pytest.mark.django_db
def test_patch_writes_no_audit_rows(
    member_client, acme, sent_audit_events, django_capture_on_commit_callbacks
):
    member_client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

    with django_capture_on_commit_callbacks(execute=True):
        response = member_client.patch(
            section_url("flow_editor"), {"show_minimap": False}, format="json"
        )
    assert response.status_code == status.HTTP_200_OK
    assert sent_audit_events == []

    # The same caller's profile edit is recorded, so the capture above did work.
    with django_capture_on_commit_callbacks(execute=True):
        member_client.patch(PROFILE_URL, {"display_name": "Renamed"}, format="json")
    assert [event.action for event in sent_audit_events] == [UserAction.UPDATED]


@pytest.mark.django_db
def test_api_key_cannot_patch_preferences(member_only, issue_api_key):
    raw_key, _ = issue_api_key(user=member_only)
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=raw_key)

    response = client.patch(section_url("general"), {"display_timezone": "UTC"}, format="json")

    assert response.status_code == status.HTTP_403_FORBIDDEN
    member_only.refresh_from_db()
    assert member_only.preferences == {}


@pytest.mark.django_db
def test_anonymous_cannot_patch_preferences():
    response = APIClient().patch(section_url("general"), {"display_timezone": "UTC"}, format="json")

    assert response.status_code == status.HTTP_401_UNAUTHORIZED


# ---- A stale X-Organization-Id header ----


@pytest.fixture
def header_of_an_org_the_member_left(member_of_both, beta):
    OrganizationUser.objects.filter(user=member_of_both, org=beta).delete()
    return str(beta.id)


@pytest.fixture
def header_of_a_deactivated_org(member_only, acme):
    acme.is_active = False
    acme.save(update_fields=["is_active"])
    return str(acme.id)


@pytest.fixture
def header_that_is_not_an_id():
    return "not-an-id"


@pytest.fixture
def no_org_header():
    return None


def _send_org_header(client, header: str | None) -> None:
    if header is not None:
        client.credentials(HTTP_X_ORGANIZATION_ID=header)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "header_fixture",
    [
        "header_of_an_org_the_member_left",
        "header_of_a_deactivated_org",
        "header_that_is_not_an_id",
        "no_org_header",
    ],
    ids=["org-left", "org-deactivated", "malformed", "no-header"],
)
def test_stale_org_header_does_not_block_saving_what_needs_no_org(
    request, member_client, member_only, header_fixture
):
    _send_org_header(member_client, request.getfixturevalue(header_fixture))

    response = member_client.patch(section_url("code"), {"editor_font_size": 14}, format="json")

    assert response.status_code == status.HTTP_200_OK
    assert response.json() == {**CODE_DEFAULTS, "editor_font_size": 14}
    member_only.refresh_from_db()
    assert member_only.preferences == {"code": {"editor_font_size": 14}}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("header_fixture", "expected_status", "expected_code"),
    [
        ("header_of_an_org_the_member_left", status.HTTP_403_FORBIDDEN, "org_membership_required"),
        ("header_of_a_deactivated_org", status.HTTP_403_FORBIDDEN, "organization_deactivated"),
        ("header_that_is_not_an_id", status.HTTP_400_BAD_REQUEST, "org_context_required"),
        ("no_org_header", status.HTTP_400_BAD_REQUEST, "organization_required"),
    ],
    ids=["org-left", "org-deactivated", "malformed", "no-header"],
)
def test_org_keyed_write_without_a_usable_active_org_is_refused(
    request,
    member_client,
    member_only,
    acme,
    header_fixture,
    expected_status,
    expected_code,
):
    preset = _flow_preset(acme, member_only)
    _send_org_header(member_client, request.getfixturevalue(header_fixture))

    response = member_client.patch(
        section_url("lists"), {"flow_preset_id": {str(acme.id): preset.pk}}, format="json"
    )

    assert response.status_code == expected_status
    assert response.json()["errors"][0]["code"] == expected_code
    member_only.refresh_from_db()
    assert member_only.preferences == {}


# ---- Organization-keyed preferences ----
# Pinned on the flow list's preset; every organization-keyed preference is the same
# OrgKeyedIdField. Another organization's preset is refused in the lists tables below.


@pytest.mark.django_db
def test_org_keyed_id_is_saved_and_returned_under_its_orgs_key_in_any_org(
    member_client, member_of_both, acme, beta
):
    preset = _flow_preset(acme, member_of_both)
    member_client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

    response = member_client.patch(
        section_url("lists"), {"flow_preset_id": {str(acme.id): preset.pk}}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["flow_preset_id"] == {str(acme.id): preset.pk}
    member_of_both.refresh_from_db()
    assert member_of_both.preferences == {"lists": {"flow_preset_id": {str(acme.id): preset.pk}}}
    # Working in beta, the acme choice is still returned under acme's key only, so
    # beta's list has nothing to open with.
    member_client.credentials(HTTP_X_ORGANIZATION_ID=str(beta.id))
    profile = member_client.get(PROFILE_URL)
    assert profile.json()["preferences"]["lists"]["flow_preset_id"] == {str(acme.id): preset.pk}


@pytest.mark.django_db
def test_org_keyed_write_keeps_other_orgs_entries_and_ignores_the_clients(
    member_client, member_of_both, acme, beta
):
    acme_preset = _flow_preset(acme, member_of_both)
    beta_preset = _flow_preset(beta, member_of_both)
    member_of_both.preferences = {"lists": {"flow_preset_id": {str(beta.id): beta_preset.pk}}}
    member_of_both.save(update_fields=["preferences"])
    member_client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

    response = member_client.patch(
        section_url("lists"),
        {"flow_preset_id": {str(acme.id): acme_preset.pk, str(beta.id): 999999}},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK
    expected = {str(acme.id): acme_preset.pk, str(beta.id): beta_preset.pk}
    assert response.json()["flow_preset_id"] == expected
    member_of_both.refresh_from_db()
    assert member_of_both.preferences["lists"]["flow_preset_id"] == expected


@pytest.mark.django_db
def test_org_keyed_null_entry_clears_only_the_active_org(
    member_client, member_of_both, acme, beta
):
    stored = {str(acme.id): 1, str(beta.id): 2}
    member_of_both.preferences = {"lists": {"flow_preset_id": stored}}
    member_of_both.save(update_fields=["preferences"])
    member_client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

    response = member_client.patch(
        section_url("lists"), {"flow_preset_id": {str(acme.id): None}}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK
    member_of_both.refresh_from_db()
    assert member_of_both.preferences["lists"]["flow_preset_id"] == {str(beta.id): 2}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "make_value",
    [
        lambda organization_id: [organization_id],
        lambda organization_id: {str(organization_id): True},
    ],
    ids=["list", "bool-id"],
)
def test_org_keyed_rejects_a_malformed_value(member_client, member_only, acme, make_value):
    member_client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

    response = member_client.patch(
        section_url("lists"), {"flow_preset_id": make_value(acme.id)}, format="json"
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    member_only.refresh_from_db()
    assert member_only.preferences == {}


@pytest.mark.django_db
def test_org_keyed_entry_of_an_org_the_user_left_is_not_effective(
    member_client, member_only, acme, beta
):
    stored = {str(acme.id): 1, str(beta.id): 2}
    member_only.preferences = {"lists": {"flow_preset_id": stored}}
    member_only.save(update_fields=["preferences"])

    response = member_client.get(PROFILE_URL)

    assert response.json()["preferences"]["lists"]["flow_preset_id"] == {str(acme.id): 1}
    member_only.refresh_from_db()
    assert member_only.preferences["lists"]["flow_preset_id"] == stored


@pytest.mark.django_db
def test_org_keyed_entry_of_a_deactivated_org_is_not_effective(
    member_of_both, acme, beta
):
    stored = {str(acme.id): 1, str(beta.id): 2}
    member_of_both.preferences = {"lists": {"flow_preset_id": stored}}
    member_of_both.save(update_fields=["preferences"])
    beta.is_active = False
    beta.save(update_fields=["is_active"])

    effective = UserPreferencesService().effective(member_of_both)

    assert effective["lists"]["flow_preset_id"] == {str(acme.id): 1}
    member_of_both.refresh_from_db()
    assert member_of_both.preferences["lists"]["flow_preset_id"] == stored


@pytest.mark.django_db
def test_org_keyed_entries_stay_effective_for_a_superadmin(superadmin, acme, beta):
    stored = {str(acme.id): 1, str(beta.id): 2}
    superadmin.preferences = {"lists": {"flow_preset_id": stored}}
    superadmin.save(update_fields=["preferences"])

    effective = UserPreferencesService().effective(superadmin)

    assert effective["lists"]["flow_preset_id"] == stored


# ---- The code section ----


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("key", "value", "accepted"),
    [
        ("python_template", "    # setup\ndef main():\n    return 1\n", True),
        # Not checked to be valid Python.
        ("python_template", "x" * 20000, True),
        ("python_template", "x" * 20001, False),
        ("python_template", "   ", False),
        ("python_template", "", False),
        ("python_template", None, True),
        ("editor_font_size", 12, True),
        ("editor_font_size", 18, True),
        ("editor_font_size", None, True),
        ("editor_font_size", 11, False),
        ("editor_font_size", 19, False),
        ("editor_word_wrap", False, True),
    ],
    ids=[
        "template-kept-as-written",
        "template-at-max-length-not-python",
        "template-over-max-length",
        "template-whitespace",
        "template-empty",
        "template-null",
        "font-min",
        "font-max",
        "font-null",
        "font-below-min",
        "font-over-max",
        "word-wrap-off",
    ],
)
def test_code_preference_values(member_client, member_only, key, value, accepted):
    response = member_client.patch(section_url("code"), {key: value}, format="json")

    member_only.refresh_from_db()
    if accepted:
        assert response.status_code == status.HTTP_200_OK
        assert response.json()[key] == value
        assert member_only.preferences == {"code": {key: value}}
    else:
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert {error["attr"] for error in response.json()["errors"]} == {key}
        assert member_only.preferences == {}


# ---- The general section's chat send key ----


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("value", "accepted"),
    [("enter", True), ("ctrl_enter", True), ("shift_enter", False), (None, False)],
    ids=["enter", "ctrl-enter", "unknown-key", "null"],
)
def test_chat_send_key_values(member_client, member_only, value, accepted):
    response = member_client.patch(section_url("general"), {"chat_send_key": value}, format="json")

    member_only.refresh_from_db()
    if accepted:
        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {**GENERAL_DEFAULTS, "chat_send_key": value}
        assert member_only.preferences == {"general": {"chat_send_key": value}}
    else:
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert [error["attr"] for error in response.json()["errors"]] == ["chat_send_key"]
        assert member_only.preferences == {}


# ---- The lists section ----


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("key", "value", "accepted"),
    [
        ("page_size", 10, True),
        ("page_size", 100, True),
        ("page_size", 50, True),
        ("page_size", None, True),
        ("page_size", 0, False),
        ("page_size", 5, False),
        ("page_size", 15, False),
        ("page_size", 110, False),
    ],
    ids=[
        "page-size-min",
        "page-size-max",
        "page-size-step-between",
        "page-size-null",
        "page-size-zero",
        "page-size-below-min",
        "page-size-not-a-multiple-of-ten",
        "page-size-over-max",
    ],
)
def test_lists_preference_values(member_client, member_only, key, value, accepted):
    response = member_client.patch(section_url("lists"), {key: value}, format="json")

    member_only.refresh_from_db()
    if accepted:
        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {**LISTS_DEFAULTS, key: value}
        assert member_only.preferences == {"lists": {key: value}}
    else:
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert {error["attr"] for error in response.json()["errors"]} == {key}
        assert member_only.preferences == {}


def _flow_preset(org, author, **fields) -> FlowFilterPreset:
    return FlowFilterPreset.objects.create(org=org, created_by=author, name="Flows", **fields)


def _tool_preset(org, author, **fields) -> ToolFilterPreset:
    return ToolFilterPreset.objects.create(org=org, created_by=author, name="Tools", **fields)


def _sessions_preset(org, author, **fields) -> AuditFilterPreset:
    return AuditFilterPreset.objects.create(
        org=org, created_by=author, name="Sessions", domain=AuditPresetDomain.SESSIONS, **fields
    )


def _user_actions_preset(org, author, **fields) -> AuditFilterPreset:
    return AuditFilterPreset.objects.create(
        org=org,
        created_by=author,
        name="User actions",
        domain=AuditPresetDomain.USER_ACTIONS,
        **fields,
    )


@pytest.fixture
def other_admin_acme(django_user_model, acme, role_org_admin):
    user = django_user_model.objects.create_user(
        email="other-admin-acme@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=role_org_admin)
    return user


@pytest.fixture
def admin_of_both(admin_acme, beta, role_org_admin):
    OrganizationUser.objects.create(user=admin_acme, org=beta, role=role_org_admin)
    return admin_acme


def _patch_lists_in_acme(client_as, user, acme, key: str, preset_id: int):
    client = client_as(user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return client.patch(section_url("lists"), {key: {str(acme.id): preset_id}}, format="json")


# The flow and tool rows run as a Member, the audit rows as an Org Admin: a Member has
# no audit read right, so only an admin can open an audit preset at all.
@pytest.mark.django_db
@pytest.mark.parametrize(
    ("chooser_fixture", "key", "make_preset"),
    [
        ("member_only", "flow_preset_id", _flow_preset),
        ("member_only", "tool_preset_id", _tool_preset),
        ("admin_acme", "audit_sessions_preset_id", _sessions_preset),
        ("admin_acme", "audit_user_actions_preset_id", _user_actions_preset),
    ],
)
def test_lists_own_preset_is_saved(request, client_as, acme, chooser_fixture, key, make_preset):
    chooser = request.getfixturevalue(chooser_fixture)
    preset = make_preset(acme, chooser)

    response = _patch_lists_in_acme(client_as, chooser, acme, key, preset.pk)

    assert response.status_code == status.HTTP_200_OK
    assert response.json()[key] == {str(acme.id): preset.pk}
    chooser.refresh_from_db()
    assert chooser.preferences == {"lists": {key: {str(acme.id): preset.pk}}}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("key", "make_preset"),
    [
        ("audit_sessions_preset_id", _sessions_preset),
        ("audit_user_actions_preset_id", _user_actions_preset),
    ],
)
def test_lists_shared_audit_preset_of_another_member_is_saved(
    client_as, admin_acme, other_admin_acme, acme, key, make_preset
):
    preset = make_preset(acme, other_admin_acme, is_shared=True)

    response = _patch_lists_in_acme(client_as, admin_acme, acme, key, preset.pk)

    assert response.status_code == status.HTTP_200_OK
    admin_acme.refresh_from_db()
    assert admin_acme.preferences == {"lists": {key: {str(acme.id): preset.pk}}}


# A preset the user cannot open in that list is refused with the same error as an id
# that does not exist, so the answer never confirms that another user's preset is there.
# The chooser is an Org Admin, who holds every list's read right, so these rows pin the
# presets' own visibility rules, not the right.
@pytest.mark.django_db
@pytest.mark.parametrize(
    ("key", "make_refused_preset"),
    [
        ("flow_preset_id", lambda acme, beta, me, colleague: _flow_preset(acme, colleague)),
        ("tool_preset_id", lambda acme, beta, me, colleague: _tool_preset(acme, colleague)),
        (
            "audit_sessions_preset_id",
            lambda acme, beta, me, colleague: _sessions_preset(acme, colleague),
        ),
        (
            "audit_user_actions_preset_id",
            lambda acme, beta, me, colleague: _user_actions_preset(acme, colleague),
        ),
        (
            "audit_sessions_preset_id",
            lambda acme, beta, me, colleague: _user_actions_preset(acme, me),
        ),
        (
            "audit_user_actions_preset_id",
            lambda acme, beta, me, colleague: _sessions_preset(acme, colleague, is_shared=True),
        ),
        ("flow_preset_id", lambda acme, beta, me, colleague: _flow_preset(beta, me)),
        ("tool_preset_id", lambda acme, beta, me, colleague: _tool_preset(beta, me)),
        (
            "audit_sessions_preset_id",
            lambda acme, beta, me, colleague: _sessions_preset(beta, me, is_shared=True),
        ),
    ],
    ids=[
        "flow-private-of-another-member",
        "tool-private-of-another-member",
        "sessions-private-of-another-member",
        "user-actions-private-of-another-member",
        "own-preset-of-the-other-audit-tab",
        "shared-preset-of-the-other-audit-tab",
        "own-flow-preset-of-another-org",
        "own-tool-preset-of-another-org",
        "shared-audit-preset-of-another-org",
    ],
)
def test_lists_preset_the_user_cannot_open_is_refused_as_unknown(
    client_as, admin_of_both, other_admin_acme, acme, beta, key, make_refused_preset
):
    preset = make_refused_preset(acme, beta, admin_of_both, other_admin_acme)

    response = _patch_lists_in_acme(client_as, admin_of_both, acme, key, preset.pk)

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert details_by_attr(response.json()) == {
        key: [f'Invalid pk "{preset.pk}" - object does not exist.']
    }
    admin_of_both.refresh_from_db()
    assert admin_of_both.preferences == {}


def _with_own_preset(user, org, make_preset):
    return user, make_preset(org, user)


# Each preset list is gated on a read right: the audit tab's own, flows or tools. Without
# it a preset is refused exactly like an id that does not exist, so the answer does not
# reveal which preset ids exist in the organization.
@pytest.mark.django_db
@pytest.mark.parametrize(
    ("key", "make_chooser_and_preset"),
    [
        (
            "audit_sessions_preset_id",
            lambda acme, member, admin, custom_role_user: (
                member,
                _sessions_preset(acme, admin, is_shared=True),
            ),
        ),
        (
            "audit_user_actions_preset_id",
            lambda acme, member, admin, custom_role_user: (
                member,
                _user_actions_preset(acme, admin, is_shared=True),
            ),
        ),
        (
            "flow_preset_id",
            lambda acme, member, admin, custom_role_user: _with_own_preset(
                custom_role_user(
                    acme, "no-flows-read@example.com", {ResourceType.TOOLS: Permission.READ}
                ),
                acme,
                _flow_preset,
            ),
        ),
        (
            "tool_preset_id",
            lambda acme, member, admin, custom_role_user: _with_own_preset(
                custom_role_user(
                    acme, "no-tools-read@example.com", {ResourceType.FLOWS: Permission.READ}
                ),
                acme,
                _tool_preset,
            ),
        ),
    ],
    ids=[
        "member-picks-a-shared-sessions-preset",
        "member-picks-a-shared-user-actions-preset",
        "own-flow-preset-without-flows-read",
        "own-tool-preset-without-tools-read",
    ],
)
def test_lists_preset_without_the_lists_read_right_is_refused_as_unknown(
    client_as, member_only, admin_acme, custom_role_user, acme, key, make_chooser_and_preset
):
    chooser, preset = make_chooser_and_preset(acme, member_only, admin_acme, custom_role_user)

    response = _patch_lists_in_acme(client_as, chooser, acme, key, preset.pk)

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert details_by_attr(response.json()) == {
        key: [f'Invalid pk "{preset.pk}" - object does not exist.']
    }
    chooser.refresh_from_db()
    assert chooser.preferences == {}


@pytest.mark.django_db
def test_lists_clearing_a_preset_needs_no_read_right(client_as, member_only, acme):
    member_only.preferences = {"lists": {"audit_sessions_preset_id": {str(acme.id): 7}}}
    member_only.save(update_fields=["preferences"])
    client = client_as(member_only)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

    response = client.patch(
        section_url("lists"), {"audit_sessions_preset_id": {str(acme.id): None}}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK
    member_only.refresh_from_db()
    assert member_only.preferences == {"lists": {"audit_sessions_preset_id": {}}}
