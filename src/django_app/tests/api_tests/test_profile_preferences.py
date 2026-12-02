"""PATCH /api/profile/preferences/<section>/ and the `preferences` of GET /api/profile/."""

import threading
import time
from pathlib import Path

import ai_models
import pytest
from ai_models.domain.registry import ParameterRegistry
from ai_models.models import EmbeddingConfig, LLMConfig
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
from tables.serializers.profile_preference_serializers import (
    AiPreferencesSerializer,
    VoicePreferencesSerializer,
)
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

PROFILE_URL = "/api/profile/"

PARAMETER_REGISTRY_PATH = Path(ai_models.__file__).parent / "data" / "parameter_registry.yaml"

GENERAL_DEFAULTS = {
    "display_timezone": None,
    "default_timezone": None,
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

AI_DEFAULTS = {
    "agent_llm_config_id": {},
    "agent_fallback_llm_config_id": {},
    "temperature": None,
    "max_tokens": None,
    "top_p": None,
    "timeout": None,
}

AGENTS_DEFAULTS = {
    "max_iter": None,
    "max_execution_time": None,
    "max_tool_calls": None,
    "tool_timeout": None,
    "max_retry_limit": None,
}

KNOWLEDGE_DEFAULTS = {
    "chunk_strategy": None,
    "chunk_size": None,
    "chunk_overlap": None,
    "search_limit": None,
    "similarity_threshold": None,
    "embedder_id": {},
}

VOICE_DEFAULTS = {
    "provider": None,
    "voice_by_provider": {},
    "language": None,
    "stop_prompt": None,
}

CODE_DEFAULTS = {
    "python_template": None,
    "mcp_timeout": None,
    "mcp_init_timeout": None,
    "editor_font_size": None,
    "editor_word_wrap": True,
    "editor_minimap": False,
}

LISTS_DEFAULTS = {
    "page_size": None,
    "flow_preset_id": {},
    "tool_preset_id": {},
    "audit_sessions_preset_id": {},
    "audit_user_actions_preset_id": {},
}


def section_url(section: str) -> str:
    return f"/api/profile/preferences/{section}/"


@pytest.fixture
def member_client(client_as, member_only):
    return client_as(member_only)


def _llm_config(org, name: str = "Mine") -> LLMConfig:
    return LLMConfig.objects.create(custom_name=name, org=org)


def _embedding_config(org, name: str = "Mine") -> EmbeddingConfig:
    return EmbeddingConfig.objects.create(custom_name=name, org=org)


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
    assert list(preferences) == [
        "general",
        "flow_editor",
        "ai",
        "agents",
        "knowledge",
        "voice",
        "code",
        "lists",
    ]
    assert preferences["general"] == GENERAL_DEFAULTS
    assert preferences["flow_editor"] == FLOW_EDITOR_DEFAULTS
    assert preferences["ai"] == AI_DEFAULTS
    assert preferences["agents"] == AGENTS_DEFAULTS
    assert preferences["knowledge"] == KNOWLEDGE_DEFAULTS
    assert preferences["voice"] == VOICE_DEFAULTS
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


@pytest.mark.django_db
def test_patch_rejects_a_body_that_is_not_an_object(member_client, member_only):
    response = member_client.patch(section_url("flow_editor"), "42", content_type="application/json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    member_only.refresh_from_db()
    assert member_only.preferences == {}


@pytest.mark.django_db
def test_patch_unknown_section_is_404(member_client, member_only):
    response = member_client.patch(section_url("nope"), {"edge_style": "orthogonal"}, format="json")

    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert response.json()["code"] == "preference_section_not_found"
    member_only.refresh_from_db()
    assert member_only.preferences == {}


# ---- Section registry ----


def test_register_preference_section_keeps_the_section_already_registered():
    with pytest.raises(ValueError, match="voice is already registered"):
        register_preference_section("voice", FlowEditorPreferencesSerializer)

    assert preference_sections()["voice"] is VoicePreferencesSerializer


def test_register_preference_section_rejects_a_name_outside_the_order():
    with pytest.raises(ValueError, match="theme is not in PREFERENCE_SECTION_ORDER"):
        register_preference_section("theme", FlowEditorPreferencesSerializer)

    assert "theme" not in preference_sections()


@pytest.mark.django_db
def test_openapi_schema_documents_every_section_in_order():
    schema = SchemaGenerator().get_schema(request=None, public=True)

    section_order = [
        "general",
        "flow_editor",
        "ai",
        "agents",
        "knowledge",
        "voice",
        "code",
        "lists",
    ]
    preferences_component = schema["components"]["schemas"]["ProfilePreferences"]
    assert list(preferences_component["properties"]) == section_order
    section_parameter = next(
        parameter
        for parameter in schema["paths"]["/api/profile/preferences/{section}/"]["patch"]["parameters"]
        if parameter["name"] == "section"
    )
    # drf-spectacular sorts a parameter's enum by name.
    assert section_parameter["schema"]["enum"] == [
        "agents",
        "ai",
        "code",
        "flow_editor",
        "general",
        "knowledge",
        "lists",
        "voice",
    ]
    # The moved section serializers keep their component and enum names.
    components = schema["components"]["schemas"]
    voice_property = preferences_component["properties"]["voice"]
    assert voice_property["$ref"] == "#/components/schemas/VoicePreferences"
    provider_options = components["VoicePreferences"]["properties"]["provider"]["oneOf"]
    provider_refs = [option.get("$ref") for option in provider_options]
    assert "#/components/schemas/RealtimeProviderEnum" in provider_refs
    # The frontend is written against this enum name.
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
    response = member_client.patch(section_url("general"), {"default_timezone": zone}, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    member_only.refresh_from_db()
    assert member_only.preferences == {}


@pytest.mark.django_db
def test_patch_null_timezone_follows_the_browser_again(member_client, member_only):
    member_only.preferences = {"general": {"display_timezone": "UTC", "default_timezone": "UTC"}}
    member_only.save(update_fields=["preferences"])

    response = member_client.patch(section_url("general"), {"display_timezone": None}, format="json")

    assert response.status_code == status.HTTP_200_OK
    assert response.json() == {**GENERAL_DEFAULTS, "default_timezone": "UTC"}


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

    response = member_client.patch(section_url("ai"), {"temperature": 0.5}, format="json")

    assert response.status_code == status.HTTP_200_OK
    assert response.json() == {**AI_DEFAULTS, "temperature": 0.5}
    member_only.refresh_from_db()
    assert member_only.preferences == {"ai": {"temperature": 0.5}}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("header_fixture", "expected_status", "expected_code"),
    [
        ("header_of_an_org_the_member_left", status.HTTP_403_FORBIDDEN, "org_membership_required"),
        ("header_of_a_deactivated_org", status.HTTP_403_FORBIDDEN, "organization_deactivated"),
        ("header_that_is_not_an_id", status.HTTP_400_BAD_REQUEST, "org_context_required"),
        ("no_org_header", status.HTTP_400_BAD_REQUEST, "invalid"),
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
    llm_config = _llm_config(acme)
    _send_org_header(member_client, request.getfixturevalue(header_fixture))

    response = member_client.patch(
        section_url("ai"), {"agent_llm_config_id": {str(acme.id): llm_config.pk}}, format="json"
    )

    assert response.status_code == expected_status
    assert response.json()["code"] == expected_code
    member_only.refresh_from_db()
    assert member_only.preferences == {}


# ---- Organization-keyed preferences ----


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("section", "key", "make_config"),
    [
        ("ai", "agent_llm_config_id", _llm_config),
        ("knowledge", "embedder_id", _embedding_config),
    ],
)
def test_org_keyed_id_is_saved_and_returned_under_its_orgs_key_in_any_org(
    member_client, member_of_both, acme, beta, section, key, make_config
):
    config = make_config(acme)
    member_client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

    response = member_client.patch(
        section_url(section), {key: {str(acme.id): config.pk}}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json()[key] == {str(acme.id): config.pk}
    member_of_both.refresh_from_db()
    assert member_of_both.preferences == {section: {key: {str(acme.id): config.pk}}}
    # Working in beta, the acme choice is still returned under acme's key only, so
    # beta's form has nothing to preselect.
    member_client.credentials(HTTP_X_ORGANIZATION_ID=str(beta.id))
    profile = member_client.get(PROFILE_URL)
    assert profile.json()["preferences"][section][key] == {str(acme.id): config.pk}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("section", "key", "make_config"),
    [
        ("ai", "agent_llm_config_id", _llm_config),
        ("ai", "agent_fallback_llm_config_id", _llm_config),
        ("knowledge", "embedder_id", _embedding_config),
    ],
)
def test_org_keyed_config_from_other_org_is_400(
    member_client, member_only, acme, beta, section, key, make_config
):
    beta_config = make_config(beta, "Theirs")
    member_client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

    response = member_client.patch(
        section_url(section),
        {key: {str(acme.id): beta_config.pk}},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    member_only.refresh_from_db()
    assert member_only.preferences == {}


@pytest.mark.django_db
def test_org_keyed_write_keeps_other_orgs_entries_and_ignores_the_clients(
    member_client, member_of_both, acme, beta
):
    acme_llm_config = _llm_config(acme)
    beta_llm_config = _llm_config(beta)
    member_of_both.preferences = {
        "ai": {"agent_llm_config_id": {str(beta.id): beta_llm_config.pk}}
    }
    member_of_both.save(update_fields=["preferences"])
    member_client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

    response = member_client.patch(
        section_url("ai"),
        {"agent_llm_config_id": {str(acme.id): acme_llm_config.pk, str(beta.id): 999999}},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK
    expected = {str(acme.id): acme_llm_config.pk, str(beta.id): beta_llm_config.pk}
    assert response.json()["agent_llm_config_id"] == expected
    member_of_both.refresh_from_db()
    assert member_of_both.preferences["ai"]["agent_llm_config_id"] == expected


@pytest.mark.django_db
def test_org_keyed_null_entry_clears_only_the_active_org(
    member_client, member_of_both, acme, beta
):
    stored = {str(acme.id): 1, str(beta.id): 2}
    member_of_both.preferences = {"ai": {"agent_llm_config_id": stored}}
    member_of_both.save(update_fields=["preferences"])
    member_client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

    response = member_client.patch(
        section_url("ai"), {"agent_llm_config_id": {str(acme.id): None}}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK
    member_of_both.refresh_from_db()
    assert member_of_both.preferences["ai"]["agent_llm_config_id"] == {str(beta.id): 2}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "make_value",
    [
        lambda organization_id: [organization_id],
        lambda organization_id: {str(organization_id): True},
    ],
    ids=["list", "bool-id"],
)
def test_org_keyed_rejects_a_malformed_value(member_client, acme, make_value):
    member_client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

    response = member_client.patch(
        section_url("ai"), {"agent_llm_config_id": make_value(acme.id)}, format="json"
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.django_db
def test_org_keyed_entry_of_an_org_the_user_left_is_not_effective(
    member_client, member_only, acme, beta
):
    member_only.preferences = {
        "ai": {"agent_llm_config_id": {str(acme.id): 1, str(beta.id): 2}}
    }
    member_only.save(update_fields=["preferences"])

    response = member_client.get(PROFILE_URL)

    assert response.json()["preferences"]["ai"]["agent_llm_config_id"] == {str(acme.id): 1}
    member_only.refresh_from_db()
    assert member_only.preferences["ai"]["agent_llm_config_id"] == {
        str(acme.id): 1,
        str(beta.id): 2,
    }


@pytest.mark.django_db
def test_org_keyed_entry_of_a_deactivated_org_is_not_effective(
    member_of_both, acme, beta
):
    stored = {str(acme.id): 1, str(beta.id): 2}
    member_of_both.preferences = {"ai": {"agent_llm_config_id": stored}}
    member_of_both.save(update_fields=["preferences"])
    beta.is_active = False
    beta.save(update_fields=["is_active"])

    effective = UserPreferencesService().effective(member_of_both)

    assert effective["ai"]["agent_llm_config_id"] == {str(acme.id): 1}
    member_of_both.refresh_from_db()
    assert member_of_both.preferences["ai"]["agent_llm_config_id"] == stored


@pytest.mark.django_db
def test_org_keyed_entries_stay_effective_for_a_superadmin(superadmin, acme, beta):
    stored = {str(acme.id): 1, str(beta.id): 2}
    superadmin.preferences = {"ai": {"agent_llm_config_id": stored}}
    superadmin.save(update_fields=["preferences"])

    effective = UserPreferencesService().effective(superadmin)

    assert effective["ai"]["agent_llm_config_id"] == stored


# ---- The ai, agents and knowledge sections ----


# Each limit from both sides: the value just inside is saved, the one just outside is not.
@pytest.mark.django_db
@pytest.mark.parametrize(
    ("section", "key", "value", "accepted"),
    [
        ("ai", "temperature", 0, True),
        ("ai", "temperature", -0.01, False),
        ("ai", "temperature", 2, True),
        ("ai", "temperature", 2.01, False),
        ("ai", "temperature", "nan", False),
        # null is how "reset to default" clears a value.
        ("ai", "temperature", None, True),
        ("ai", "max_tokens", 500, True),
        ("ai", "max_tokens", 499, False),
        ("ai", "max_tokens", 2147483647, True),
        ("ai", "max_tokens", 2147483648, False),
        ("ai", "top_p", 0.01, True),
        ("ai", "top_p", 0, False),
        ("ai", "top_p", 1, True),
        ("ai", "top_p", 1.01, False),
        ("ai", "timeout", 1, True),
        ("ai", "timeout", 0.99, False),
        ("ai", "timeout", 600, True),
        ("ai", "timeout", 600.01, False),
        ("agents", "max_iter", 1, True),
        ("agents", "max_iter", 0, False),
        ("agents", "max_iter", 90, True),
        ("agents", "max_iter", 91, False),
        ("agents", "max_execution_time", 60, True),
        ("agents", "max_execution_time", 59, False),
        ("agents", "max_execution_time", 1800, True),
        ("agents", "max_execution_time", 1801, False),
        ("agents", "max_tool_calls", 1, True),
        ("agents", "max_tool_calls", 0, False),
        ("agents", "max_tool_calls", 300, True),
        ("agents", "max_tool_calls", 301, False),
        ("agents", "tool_timeout", 10, True),
        ("agents", "tool_timeout", 9, False),
        ("agents", "tool_timeout", 1800, True),
        ("agents", "tool_timeout", 1801, False),
        ("agents", "max_retry_limit", 0, True),
        ("agents", "max_retry_limit", -1, False),
        ("agents", "max_retry_limit", 10, True),
        ("agents", "max_retry_limit", 11, False),
        ("agents", "max_iter", None, True),
        # The chunk size limits within reach of the default overlap, and the overlap
        # limits within reach of the default size, are in the chunk pair table below.
        ("knowledge", "chunk_size", 19, False),
        ("knowledge", "chunk_size", 8000, True),
        ("knowledge", "chunk_size", 8001, False),
        ("knowledge", "chunk_overlap", 0, True),
        ("knowledge", "chunk_overlap", -1, False),
        ("knowledge", "search_limit", 1, True),
        ("knowledge", "search_limit", 0, False),
        ("knowledge", "search_limit", 1000, True),
        ("knowledge", "search_limit", 1001, False),
        ("knowledge", "similarity_threshold", 0, True),
        ("knowledge", "similarity_threshold", -0.01, False),
        ("knowledge", "similarity_threshold", 1, True),
        ("knowledge", "similarity_threshold", 1.01, False),
        ("knowledge", "chunk_size", None, True),
    ],
)
def test_numeric_preference_limits(member_client, member_only, section, key, value, accepted):
    response = member_client.patch(section_url(section), {key: value}, format="json")

    member_only.refresh_from_db()
    if accepted:
        assert response.status_code == status.HTTP_200_OK
        assert response.json()[key] == value
        assert member_only.preferences == {section: {key: value}}
    else:
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert member_only.preferences == {}


@pytest.mark.parametrize("name", ["temperature", "max_tokens", "top_p"])
def test_ai_ranges_match_the_parameter_registry(name):
    registry = ParameterRegistry.load(PARAMETER_REGISTRY_PATH)
    setting = registry.parameter(name)
    field = AiPreferencesSerializer().fields[name]

    assert (field.min_value, field.max_value) == (setting.minimum, setting.maximum)


# ---- The knowledge section ----


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("value", "accepted"),
    [("token", True), ("character", True), ("markdown", False), (None, True)],
    ids=["token", "character", "not-for-every-file-type", "null"],
)
def test_knowledge_chunk_strategy_is_one_every_file_type_allows(
    member_client, member_only, value, accepted
):
    response = member_client.patch(section_url("knowledge"), {"chunk_strategy": value}, format="json")

    member_only.refresh_from_db()
    if accepted:
        assert response.status_code == status.HTTP_200_OK
        assert member_only.preferences == {"knowledge": {"chunk_strategy": value}}
    else:
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert member_only.preferences == {}


# The overlap must be at most half of the size as both will be used: a key the body
# leaves out keeps its stored value, and null is the app default (size 1000, overlap 150).
@pytest.mark.django_db
@pytest.mark.parametrize(
    ("stored", "body", "refused_key"),
    [
        ({}, {"chunk_size": 299}, "chunk_size"),
        ({}, {"chunk_size": 300}, None),
        ({"chunk_overlap": 300}, {"chunk_size": 599}, "chunk_size"),
        ({}, {"chunk_overlap": 501}, "chunk_overlap"),
        ({}, {"chunk_overlap": 500}, None),
        ({"chunk_size": 500}, {"chunk_overlap": 251}, "chunk_overlap"),
        ({}, {"chunk_size": 100, "chunk_overlap": 50}, None),
        ({}, {"chunk_size": 100, "chunk_overlap": 51}, "chunk_overlap"),
        ({}, {"chunk_size": 101, "chunk_overlap": 51}, "chunk_overlap"),
        ({}, {"chunk_size": 20, "chunk_overlap": 0}, None),
        ({}, {"chunk_size": 8000, "chunk_overlap": 1000}, None),
        ({}, {"chunk_size": 8000, "chunk_overlap": 1001}, "chunk_overlap"),
        ({"chunk_size": 100, "chunk_overlap": 50}, {"chunk_overlap": None}, "chunk_overlap"),
        ({"chunk_size": 2000, "chunk_overlap": 501}, {"chunk_size": None}, "chunk_size"),
        ({"chunk_size": 100, "chunk_overlap": 50}, {"chunk_size": None, "chunk_overlap": None}, None),
    ],
    ids=[
        "size-just-under-twice-the-default-overlap",
        "size-exactly-twice-the-default-overlap",
        "size-just-under-twice-the-stored-overlap",
        "overlap-just-over-half-the-default-size",
        "overlap-exactly-half-the-default-size",
        "overlap-just-over-half-the-stored-size",
        "pair-that-fits-only-together",
        "pair-just-over-half-patched-together",
        "odd-size-rounds-the-half-down",
        "lowest-size-limit",
        "highest-overlap-limit",
        "overlap-above-its-limit",
        "overlap-reset-to-default-over-half-the-stored-size",
        "size-reset-to-default-under-twice-the-stored-overlap",
        "both-reset-together",
    ],
)
def test_knowledge_chunk_overlap_is_at_most_half_the_chunk_size(
    member_client, member_only, stored, body, refused_key
):
    member_only.preferences = {"knowledge": stored} if stored else {}
    member_only.save(update_fields=["preferences"])
    stored_before = member_only.preferences

    response = member_client.patch(section_url("knowledge"), body, format="json")

    member_only.refresh_from_db()
    if refused_key is None:
        assert response.status_code == status.HTTP_200_OK
        assert member_only.preferences == {"knowledge": {**stored, **body}}
    else:
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.json()["message"].startswith(f"{refused_key}: ")
        assert member_only.preferences == stored_before


# ---- The voice section ----


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("key", "value", "accepted"),
    [
        ("provider", "openai", True),
        ("provider", "elevenlabs", True),
        ("provider", "gemini", True),
        ("provider", "azure", False),
        ("provider", "OpenAI", False),
        ("provider", None, True),
        (
            "voice_by_provider",
            {"openai": "alloy", "elevenlabs": "21m00Tcm4TlvDq8ikWAM", "gemini": "Puck"},
            True,
        ),
        ("voice_by_provider", {"openai": "v" * 100}, True),
        # A valid voice next to the refused one is not saved either.
        ("voice_by_provider", {"gemini": "Puck", "openai": "v" * 101}, False),
        ("voice_by_provider", {"openai": "   "}, False),
        ("voice_by_provider", {"openai": None}, False),
        ("voice_by_provider", ["alloy"], False),
        ("voice_by_provider", None, False),
        ("language", "uk", True),
        ("language", "ukr", False),
        ("language", "u", False),
        ("language", "UK", False),
        ("language", "", False),
        ("language", None, True),
        ("stop_prompt", "s" * 255, True),
        ("stop_prompt", "s" * 256, False),
        ("stop_prompt", "   ", False),
        ("stop_prompt", None, True),
    ],
    ids=[
        "provider-openai",
        "provider-elevenlabs",
        "provider-gemini",
        "provider-unknown",
        "provider-wrong-case",
        "provider-null",
        "voices-of-every-provider",
        "voice-at-max-length",
        "voice-over-max-length",
        "voice-whitespace",
        "voice-null",
        "voices-not-an-object",
        "voices-null",
        "language-two-letters",
        "language-three-letters",
        "language-one-letter",
        "language-upper-case",
        "language-empty",
        "language-null",
        "stop-prompt-at-max-length",
        "stop-prompt-over-max-length",
        "stop-prompt-whitespace",
        "stop-prompt-null",
    ],
)
def test_voice_preference_values(member_client, member_only, key, value, accepted):
    response = member_client.patch(section_url("voice"), {key: value}, format="json")

    member_only.refresh_from_db()
    if accepted:
        assert response.status_code == status.HTTP_200_OK
        assert response.json()[key] == value
        assert member_only.preferences == {"voice": {key: value}}
    else:
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.json()["message"].startswith(f"{key}: ")
        assert member_only.preferences == {}


@pytest.mark.django_db
def test_voice_of_an_unknown_provider_is_refused_by_name(member_client, member_only):
    response = member_client.patch(
        section_url("voice"),
        {"voice_by_provider": {"openai": "   ", "azure": "alloy"}},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    message = response.json()["message"]
    assert message.startswith("voice_by_provider: azure: Unknown provider.")
    assert message.endswith("; openai: This field may not be blank.")
    member_only.refresh_from_db()
    assert member_only.preferences == {}


# A write replaces the whole dict: a provider the body leaves out loses its voice.
@pytest.mark.django_db
@pytest.mark.parametrize(
    "body",
    [{"openai": "echo"}, {}],
    ids=["changes-one-and-drops-the-other", "empty-object-clears-every-provider"],
)
def test_voice_by_provider_is_replaced_as_a_whole(member_client, member_only, body):
    member_only.preferences = {
        "voice": {"voice_by_provider": {"openai": "alloy", "gemini": "Puck"}, "language": "uk"}
    }
    member_only.save(update_fields=["preferences"])

    response = member_client.patch(section_url("voice"), {"voice_by_provider": body}, format="json")

    assert response.status_code == status.HTTP_200_OK
    assert response.json() == {**VOICE_DEFAULTS, "voice_by_provider": body, "language": "uk"}
    member_only.refresh_from_db()
    assert member_only.preferences == {"voice": {"voice_by_provider": body, "language": "uk"}}


# ---- The code section ----


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("key", "value", "accepted"),
    [
        ("python_template", "    # setup\ndef main():\n    return 1\n", True),
        ("python_template", "x" * 20000, True),
        ("python_template", "x" * 20001, False),
        ("python_template", "   ", False),
        ("python_template", None, True),
        ("mcp_timeout", 1, True),
        ("mcp_timeout", 0, False),
        ("mcp_timeout", 1800, True),
        ("mcp_timeout", 1801, False),
        ("mcp_timeout", 1.5, False),
        ("mcp_timeout", 10**400, False),
        ("mcp_timeout", None, True),
        ("mcp_init_timeout", 1, True),
        ("mcp_init_timeout", 0, False),
        ("mcp_init_timeout", 120, True),
        ("mcp_init_timeout", 121, False),
        ("editor_font_size", 12, True),
        ("editor_font_size", 18, True),
        ("editor_font_size", None, True),
        ("editor_font_size", 11, False),
        ("editor_font_size", 19, False),
        ("editor_word_wrap", False, True),
        ("editor_minimap", True, True),
    ],
    ids=[
        "template-kept-as-written",
        "template-at-max-length",
        "template-over-max-length",
        "template-whitespace",
        "template-null",
        "timeout-min",
        "timeout-below-min",
        "timeout-max",
        "timeout-over-max",
        "timeout-not-whole-seconds",
        "timeout-too-large-for-a-float",
        "timeout-null",
        "init-timeout-min",
        "init-timeout-below-min",
        "init-timeout-max",
        "init-timeout-over-max",
        "font-min",
        "font-max",
        "font-null",
        "font-below-min",
        "font-over-max",
        "word-wrap-off",
        "minimap-on",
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
        assert response.json()["message"].startswith(f"{key}: ")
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
        assert response.json()["message"].startswith("chat_send_key: ")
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
        assert response.json()["message"].startswith(f"{key}: ")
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
    assert response.json()["message"] == f'{key}: Invalid pk "{preset.pk}" - object does not exist.'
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
    assert response.json()["message"] == f'{key}: Invalid pk "{preset.pk}" - object does not exist.'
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
