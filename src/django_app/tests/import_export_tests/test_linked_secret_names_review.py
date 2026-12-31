"""What the import review lists from the entities of a file that name a linked secret.

The names decide whether the dialog asks at all: a config or tool brought with a key sends
it to an address of the file's choosing. A caller who may not learn which secrets exist
still gets every name of the file. What becomes of each name is tested with the import, in
`test_linked_secret_names_transfer.py`.
"""

import pytest
from django.test import override_settings

from import_export.constants import IMPORT_VERSION
from import_export.enums import EntityType
from import_export.services.inspect_service import InspectService
from rbac.models.enums import Permission
from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.import_export_tests.linked_secret_sites import (  # noqa: F401  -- fixtures
    LINKED_NAME,
    LLM_SITE,
    importer,
    linkable_secret,
    site,
    telegram_api,
)
from tests.import_export_tests.secret_marker_sites import (
    MARKED_NAME,
    SHARED_SURFACE_SITE,
    inspect_flow,
)
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

MODELS = {
    EntityType.LLM_MODEL: [{"id": 5, "name": "gpt-4o", "provider_name": "openai"}],
    EntityType.EMBEDDING_MODEL: [{"id": 5, "name": "embedder", "provider_name": "openai"}],
}


def _review_items(entity_type: EntityType, *entries: dict) -> list[dict]:
    data = {
        "main_entity": EntityType.GRAPH,
        "version": IMPORT_VERSION,
        **MODELS,
        entity_type: list(entries),
    }
    return InspectService().inspect(data)["review_items"]


def _config_item(kind: str, **fields) -> dict:
    return {
        "kind": kind,
        "file_index": 0,
        "name": "Config",
        "model_is_url": False,
        "connection": {},
        "secret_names": ["A_KEY"],
        **fields,
    }


@pytest.mark.parametrize(
    ("entity_type", "entry", "expected_item"),
    [
        pytest.param(
            EntityType.LLM_CONFIG,
            {"custom_name": "Config", "model": 5, "api_key_secret_name": "A_KEY"},
            _config_item("llm_config", provider_name="openai", model_name="gpt-4o"),
            id="llm-with-only-a-key",
        ),
        pytest.param(
            EntityType.LLM_CONFIG,
            {
                "custom_name": "Config",
                "model": 5,
                "extra_headers": {"X-Key": "epicstaff_secret(B_KEY)"},
                "api_key_secret_name": "A_KEY",
            },
            _config_item(
                "llm_config",
                provider_name="openai",
                model_name="gpt-4o",
                secret_names=["A_KEY", "B_KEY"],
            ),
            id="llm-with-a-key-and-a-marker",
        ),
        pytest.param(
            EntityType.EMBEDDING_CONFIG,
            {"custom_name": "Config", "model": 5, "api_key_secret_name": "A_KEY"},
            _config_item("embedding_config", provider_name="openai", model_name="embedder"),
            id="embedding",
        ),
        pytest.param(
            EntityType.DECISION_CONFIG,
            {
                "custom_name": "Config",
                "provider": "typesafe",
                "model_name": "typesafe/jev-1.14.0",
                "connection": {},
                "api_key_secret_name": "A_KEY",
            },
            _config_item(
                "decision_config", provider_name="typesafe", model_name="typesafe/jev-1.14.0"
            ),
            id="decision-with-only-a-key",
        ),
        pytest.param(
            EntityType.DECISION_CONFIG,
            {
                "custom_name": "Config",
                "provider": "laya",
                "model_name": "laya/english",
                "connection": {"base_url": "https://decider.example"},
                "api_key_secret_name": None,
            },
            _config_item(
                "decision_config",
                provider_name="laya",
                model_name="laya/english",
                connection={"base_url": "https://decider.example"},
                secret_names=[],
            ),
            id="decision-with-only-an-address",
        ),
        pytest.param(
            EntityType.OPENAI_REALTIME_CONFIG,
            {
                "custom_name": "Config",
                "model_name": "gpt-realtime",
                "base_url": None,
                "api_key_secret_name": "B_KEY",
                "transcription_api_key_secret_name": "A_KEY",
            },
            {
                "kind": "openai_realtime_config",
                "file_index": 0,
                "name": "Config",
                "model_name": "gpt-realtime",
                "base_url": None,
                "secret_names": ["A_KEY", "B_KEY"],
            },
            id="openai-voice",
        ),
        pytest.param(
            EntityType.ELEVENLABS_REALTIME_CONFIG,
            {
                "custom_name": "Config",
                "model_name": "eleven_turbo_v2_5",
                "api_key_secret_name": "A_KEY",
            },
            _config_item(
                "elevenlabs_realtime_config",
                provider_name="elevenlabs",
                model_name="eleven_turbo_v2_5",
            ),
            id="elevenlabs-voice",
        ),
        pytest.param(
            EntityType.GEMINI_REALTIME_CONFIG,
            {"custom_name": "Config", "model_name": "gemini-live", "api_key_secret_name": "A_KEY"},
            _config_item(
                "gemini_realtime_config", provider_name="gemini", model_name="gemini-live"
            ),
            id="gemini-voice",
        ),
        pytest.param(
            EntityType.MCP_TOOL,
            {"name": "Tool", "transport": "https://mcp.example.com", "auth_secret_name": "A_KEY"},
            {
                "kind": "mcp_tool",
                "name": "Tool",
                "transport": "https://mcp.example.com",
                "secret_names": ["A_KEY"],
            },
            id="mcp-tool",
        ),
        pytest.param(
            EntityType.MCP_TOOL,
            {"name": "Tool", "transport": "https://mcp.example.com"},
            {
                "kind": "mcp_tool",
                "name": "Tool",
                "transport": "https://mcp.example.com",
                "secret_names": [],
            },
            id="mcp-tool-without-a-secret",
        ),
    ],
)
def test_the_review_lists_the_entity_with_the_secrets_it_names(entity_type, entry, expected_item):
    assert _review_items(entity_type, entry) == [expected_item]


@pytest.mark.parametrize(
    ("entity_type", "fields"),
    [
        (EntityType.DECISION_CONFIG, {"provider": "typesafe"}),
        (EntityType.OPENAI_REALTIME_CONFIG, {}),
        (EntityType.ELEVENLABS_REALTIME_CONFIG, {}),
        (EntityType.GEMINI_REALTIME_CONFIG, {}),
    ],
)
def test_only_the_configs_that_name_a_secret_are_listed_at_their_place_in_the_file(
    entity_type, fields
):
    """An entry with nothing to decide must not open the dialog on every import."""
    plain = {"custom_name": "Plain", "model_name": "m", "api_key_secret_name": None, **fields}
    named = {**plain, "custom_name": "Named", "api_key_secret_name": "A_KEY"}

    items = _review_items(entity_type, plain, named)

    assert [(item["name"], item["file_index"]) for item in items] == [("Named", 1)]


@pytest.mark.parametrize("provider", ["llm", "no-such-provider"])
def test_a_decision_config_that_takes_no_key_is_not_listed_for_the_one_it_names(provider):
    """The import gives it no key, so there is nothing to decide."""
    entry = {
        "custom_name": "Config",
        "provider": provider,
        "model_name": None,
        "connection": {},
        "api_key_secret_name": "A_KEY",
    }

    assert _review_items(EntityType.DECISION_CONFIG, entry) == []


@pytest.mark.django_db
@pytest.mark.usefixtures("server_without_public_https", "telegram_api")
def test_a_caller_who_may_not_read_secrets_gets_the_name_of_every_place_of_the_file(
    site, importer, beta
):
    """No review item names the secret of a trigger, a bot or a surface: `secret_names` does."""
    export_data = site.file(beta, linkable_secret(beta))
    export_data[EntityType.SURFACE] = SHARED_SURFACE_SITE.file(beta)[EntityType.SURFACE]

    response = inspect_flow(importer(Permission.USE | Permission.CREATE), export_data)

    assert response.status_code == 200, response.content
    assert response.data["secret_names"] == [LINKED_NAME, MARKED_NAME]
    assert response.data["secret_outcomes"] is None


@pytest.mark.django_db
@override_settings(REALTIME_ENABLED=False)
@pytest.mark.parametrize(
    ("entity_type", "fields"),
    [
        pytest.param(
            EntityType.OPENAI_REALTIME_CONFIG,
            {"model_name": "gpt-realtime"},
            id="voice-config-while-voice-is-off",
        ),
        pytest.param(
            EntityType.DECISION_CONFIG,
            {"provider": "llm", "model_name": None, "connection": {}},
            id="decision-config-that-takes-no-key",
        ),
    ],
)
def test_a_caller_who_may_not_read_secrets_gets_no_name_the_import_never_uses(
    entity_type, fields, importer, beta
):
    """The caller would be asked about a secret the import neither links nor creates."""
    export_data = LLM_SITE.file(beta, linkable_secret(beta))
    export_data[entity_type] = [
        {"id": 901, "custom_name": "Config", "api_key_secret_name": "UNUSED_KEY", **fields}
    ]

    response = inspect_flow(importer(Permission.USE | Permission.CREATE), export_data)

    assert response.status_code == 200, response.content
    assert response.data["secret_names"] == [LINKED_NAME]
