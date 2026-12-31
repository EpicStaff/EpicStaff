"""Org scoping of the per-org default models and the runtime models reached
through other rows (RealtimeAgentChat, ConversationRecording, PythonCodeResult,
RealtimeSessionItem, run-python-code)."""

import pytest
from rest_framework.test import APIClient

from agents.models import AgentDefinition
from ai_models.models import DefaultModels, EmbeddingConfig, LLMConfig
from tables.models.python_models import PythonCode, PythonCodeResult
from realtime.models import (
    ConversationRecording,
    RealtimeAgentChat,
    RealtimeAgentDefinition,
    RealtimeSessionItem,
)
from rbac.models import Organization, OrganizationUser, Role
from rbac.models.enums import BuiltInRole
from tests.services_tests.test_run_code_storage_credentials import gateway  # noqa: F401
from tests.voice_recording_files import wav_upload
from tools.models import PythonCodeTool


@pytest.fixture
def org_a(db):
    return Organization.objects.create(name="Org A")


@pytest.fixture
def org_b(db):
    return Organization.objects.create(name="Org B")


def _member(django_user_model, org, email):
    role = Role.objects.get(name=BuiltInRole.MEMBER, is_built_in=True, org__isnull=True)
    user = django_user_model.objects.create_user(email=email, password="StrongPass123!")
    OrganizationUser.objects.create(user=user, org=org, role=role)
    return user


def _org_admin(django_user_model, org, email):
    role = Role.objects.get(
        name=BuiltInRole.ORG_ADMIN, is_built_in=True, org__isnull=True
    )
    user = django_user_model.objects.create_user(email=email, password="StrongPass123!")
    OrganizationUser.objects.create(user=user, org=org, role=role)
    return user


def _client(user, org):
    c = APIClient()
    c.force_authenticate(user=user)
    c.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
    return c


@pytest.fixture
def client_member(db, django_user_model, org_a):
    return _client(_member(django_user_model, org_a, "gm@example.com"), org_a)


@pytest.fixture
def client_org_admin(db, django_user_model, org_a):
    # Org Admin holds CREATE on VOICE (bitmask=15), which Member/Viewer lack
    # (bitmask=2): the recording-create test uses it to show that even that
    # role is refused, since only the realtime service's SYSTEM key creates.
    return _client(_org_admin(django_user_model, org_a, "voice-admin@example.com"), org_a)


@pytest.fixture
def client_super(db, django_user_model, org_a):
    root = django_user_model.objects.create_user(
        email="groot@example.com", password="StrongPass123!", is_superadmin=True
    )
    return _client(root, org_a)


# ---- default-models: one row per org, LLM_CONFIGS UPDATE write ----


@pytest.mark.django_db
def test_default_models_write_denied_for_member(client_member, org_a):
    assert (
        client_member.put("/api/default-models/", {}, format="json").status_code == 403
    )
    assert not DefaultModels.objects.filter(org=org_a).exists()


DEFAULT_MODEL_FIELDS = pytest.mark.parametrize(
    ("field_name", "config_model"),
    [
        ("agent_llm_config", LLMConfig),
        ("flow_assistant_llm_config", LLMConfig),
        ("cdt_llm_config", LLMConfig),
        ("embedding_config", EmbeddingConfig),
    ],
)


@DEFAULT_MODEL_FIELDS
@pytest.mark.django_db
def test_default_models_write_rejects_other_orgs_config(
    client_org_admin, org_a, org_b, field_name, config_model
):
    foreign_config = config_model.objects.create(custom_name="foreign-config", org=org_b)

    resp = client_org_admin.put(
        "/api/default-models/", {field_name: foreign_config.id}, format="json"
    )

    assert resp.status_code == 400, resp.data
    assert [item["attr"] for item in resp.data["errors"]] == [field_name]
    assert getattr(DefaultModels.load_for_org(org_a.id), f"{field_name}_id") is None


@pytest.mark.django_db
def test_default_models_kept_separately_per_org(django_user_model, org_a, org_b):
    config_a = LLMConfig.objects.create(custom_name="llm-a", org=org_a)
    config_b = LLMConfig.objects.create(custom_name="llm-b", org=org_b)
    client_a = _client(_org_admin(django_user_model, org_a, "dm-a@example.com"), org_a)
    client_b = _client(_org_admin(django_user_model, org_b, "dm-b@example.com"), org_b)

    client_a.put("/api/default-models/", {"agent_llm_config": config_a.id}, format="json")
    client_b.put("/api/default-models/", {"agent_llm_config": config_b.id}, format="json")

    assert client_a.get("/api/default-models/").data["agent_llm_config"] == config_a.id
    assert client_b.get("/api/default-models/").data["agent_llm_config"] == config_b.id


# ---- RealtimeAgentChat: scoped via rt_agent_definition -> agent_definition -> org ----


def _chat(org):
    agent_definition = AgentDefinition.objects.create(org=org, name="a")
    rt_definition = RealtimeAgentDefinition.objects.create(
        agent_definition=agent_definition
    )
    return RealtimeAgentChat.objects.create(
        rt_agent_definition=rt_definition, connection_key="k"
    )


@pytest.mark.django_db
def test_realtime_agent_chat_cross_org_404(client_member, org_b):
    chat = _chat(org_b)
    assert client_member.get(f"/api/realtime-agent-chats/{chat.id}/").status_code == 404


# ---- ConversationRecording: scoped via rt_agent_chat -> rt_agent_definition -> agent_definition -> org ----


def _recording(org):
    chat = _chat(org)
    return ConversationRecording.objects.create(
        rt_agent_chat=chat,
        recording_type=ConversationRecording.RecordingType.INBOUND,
    )


@pytest.mark.django_db
def test_conversation_recording_cross_org_404(client_member, org_b):
    recording = _recording(org_b)
    assert (
        client_member.get(f"/api/conversation-recordings/{recording.id}/").status_code
        == 404
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("caller", "chat_org", "chat_reference"),
    [
        ("client_org_admin", "org_a", "rt_agent_chat"),
        ("client_org_admin", "org_b", "connection_key"),
    ],
    ids=["admin-own-chat", "admin-other-orgs-chat-by-connection-key"],
)
def test_conversation_recording_create_is_refused_to_a_jwt_session(
    request, caller, chat_org, chat_reference
):
    """Only realtime, with the SYSTEM key, creates recordings: whatever the
    role and whichever org owns the chat, a logged-in user gets 403."""
    client = request.getfixturevalue(caller)
    chat = _chat(request.getfixturevalue(chat_org))
    reference = chat.id if chat_reference == "rt_agent_chat" else chat.connection_key

    resp = client.post(
        "/api/conversation-recordings/",
        {
            chat_reference: reference,
            "recording_type": ConversationRecording.RecordingType.INBOUND,
            "file": wav_upload(),
        },
        format="multipart",
    )
    assert resp.status_code == 403, resp.data
    assert not ConversationRecording.objects.filter(rt_agent_chat=chat).exists()


def _viewer(django_user_model, org, email):
    role = Role.objects.get(name=BuiltInRole.VIEWER, is_built_in=True, org__isnull=True)
    user = django_user_model.objects.create_user(email=email, password="StrongPass123!")
    OrganizationUser.objects.create(user=user, org=org, role=role)
    return user


@pytest.fixture
def client_without_permissions(db, django_user_model, org_a):
    """A member of org_a whose custom role grants nothing (no FLOWS, no VOICE)."""
    role = Role.objects.create(name="No permissions", org=org_a, is_built_in=False)
    user = django_user_model.objects.create_user(
        email="no-perms@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org_a, role=role)
    return _client(user, org_a)


# ---- python-code-result: detail org-scoped behind FLOWS read ----


@pytest.mark.django_db
def test_python_code_result_detail_allowed_for_whoever_ran_it(
    client_member, django_user_model, org_a
):
    PythonCodeResult.objects.create(
        execution_id="exec-1",
        stdout="ok",
        org=org_a,
        created_by=django_user_model.objects.get(email="gm@example.com"),
    )
    resp = client_member.get("/api/python-code-result/exec-1/")
    assert resp.status_code == 200, resp.data
    assert resp.data["stdout"] == "ok"


@pytest.mark.django_db
@pytest.mark.parametrize("caller", ["client_member", "client_super"])
def test_python_code_result_of_a_run_by_someone_else_is_404(
    request, django_user_model, org_a, caller
):
    client = request.getfixturevalue(caller)
    colleague = _member(django_user_model, org_a, "colleague@example.com")
    PythonCodeResult.objects.create(
        execution_id="exec-1", stdout="secret output", org=org_a, created_by=colleague
    )
    PythonCodeResult.objects.create(execution_id="exec-2", stdout="secret output", org=org_a)

    assert client.get("/api/python-code-result/exec-1/").status_code == 404
    assert client.get("/api/python-code-result/exec-2/").status_code == 404


@pytest.mark.django_db
def test_python_code_result_detail_cross_org_404(client_member, org_b):
    PythonCodeResult.objects.create(
        execution_id="exec-1", stdout="secret output", org=org_b
    )
    assert client_member.get("/api/python-code-result/exec-1/").status_code == 404


@pytest.mark.django_db
def test_python_code_result_detail_denied_without_flows_read(
    client_without_permissions, org_a
):
    PythonCodeResult.objects.create(
        execution_id="exec-1", stdout="secret output", org=org_a
    )
    assert (
        client_without_permissions.get("/api/python-code-result/exec-1/").status_code
        == 403
    )


# ---- realtime-session-items: org-scoped behind VOICE read (holds base64 audio) ----


@pytest.mark.django_db
def test_realtime_session_items_show_only_the_orgs_own(client_member, org_a, org_b):
    # An item follows the agent of its chat, which shares its connection key.
    _chat(org_a)
    own = RealtimeSessionItem.objects.create(
        connection_key="k", data={"audio": "b64"}, org=org_a
    )
    foreign = RealtimeSessionItem.objects.create(
        connection_key="k", data={"audio": "b64"}, org=org_b
    )
    resp = client_member.get("/api/realtime-session-items/")
    assert resp.status_code == 200, resp.data
    assert {row["id"] for row in resp.data["results"]} == {own.id}
    assert (
        client_member.get(f"/api/realtime-session-items/{foreign.id}/").status_code
        == 404
    )


@pytest.mark.django_db
def test_realtime_session_items_denied_without_voice_read(
    client_without_permissions, org_a
):
    RealtimeSessionItem.objects.create(
        connection_key="k", data={"audio": "b64"}, org=org_a
    )
    assert (
        client_without_permissions.get("/api/realtime-session-items/").status_code
        == 403
    )


# ---- run-python-code: org-visibility scope + TOOLS.UPDATE gate ----


def _code_in_org(org):
    """A PythonCode made visible to `org` via an org-owned custom tool."""
    code = PythonCode.objects.create(code="x", entrypoint="main")
    PythonCodeTool.objects.create(
        name=f"tool-{org.id}",
        description="",
        python_code=code,
        built_in=False,
        org=org,
    )
    return code


def _code_of_another_org(org_b):
    return _code_in_org(org_b)


def _unattached_code(org_b):
    # A standalone PythonCode with no referencing tool/node/edge is visible to no
    # org (PythonCode has no org column of its own).
    return PythonCode.objects.create(code="orphan", entrypoint="main")


def _built_in_tool_code(org_b):
    # Built-in tools are global (org=None), so their code is visible to every org.
    code = PythonCode.objects.create(code="x", entrypoint="main")
    PythonCodeTool.objects.create(
        name="builtin-tool", description="", python_code=code, built_in=True, org=None
    )
    return code


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("make_code", "expected_status"),
    [(_code_of_another_org, 400), (_unattached_code, 400), (_built_in_tool_code, 200)],
    ids=["another-orgs-code", "unattached-code", "built-in-tool-code"],
)
def test_run_python_code_runs_only_code_visible_to_the_org(
    client_member, org_b, sandbox_intake, gateway, make_code, expected_status  # noqa: F811
):
    # `gateway` stands in for the storage backend: a tool's test run always gets a scratch folder.
    code = make_code(org_b)

    resp = client_member.post(
        "/api/run-python-code/",
        {"python_code_id": code.id, "variables": {}},
        format="json",
    )

    assert resp.status_code == expected_status, resp.data
    if expected_status == 400:
        assert "does not exist" in str(resp.data)
        assert sandbox_intake.bodies == []
    else:
        assert len(sandbox_intake.bodies) == 1


@pytest.mark.django_db
def test_run_python_code_denied_without_tools_update(
    django_user_model, org_a, sandbox_intake
):
    # Viewer has TOOLS read only -> blocked before any execution.
    viewer = _viewer(django_user_model, org_a, "viewer@example.com")
    client = _client(viewer, org_a)
    code = _code_in_org(org_a)
    resp = client.post(
        "/api/run-python-code/",
        {"python_code_id": code.id, "variables": {}},
        format="json",
    )
    assert resp.status_code == 403
    assert sandbox_intake.bodies == []
