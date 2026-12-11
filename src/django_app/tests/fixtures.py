import itertools
import json
from pathlib import Path
from typing import Generator
from unittest.mock import AsyncMock, MagicMock, patch
import shutil
import httpx
import pytest
from django.core.management import call_command
from django.core.cache import cache
from tables.validators.python_code_tool_config_validator import (
    PythonCodeToolConfigValidator,
)
from tables.models.python_models import PythonCodeToolConfig
from tables.models.realtime_models import OpenAIRealtimeConfig, RealtimeAgent
from tables.models.llm_models import (
    RealtimeConfig,
    RealtimeModel,
    RealtimeTranscriptionConfig,
    RealtimeTranscriptionModel,
)
from tables.models.crew_models import (
    DefaultAgentConfig,
)
from tables.clients import SandboxExecutionClient
from tables.services import run_python_code_service
from tables.services.redis_service import RedisService
from tables.services.session_manager_service import SessionManagerService
from tables.services.trigger_spec import TriggerSpec
from rbac.models import Organization
from storage_credentials.services.org_credential_store import org_credential_store
from storage_credentials.services.session_credential_service import session_credential_service
from tables.models import Agent, Session, Graph, StartNode, PythonCodeTool, PythonCode, Secret
from ai_models.models import LLMConfig, EmbeddingConfig, EmbeddingModel, LLMModel, Provider
from tables.services.secrets import secret_encryption

from tests.helpers import data_to_json_file

import fakeredis


@pytest.fixture
def reset_db():
    call_command("flush", "--noinput")


@pytest.fixture(autouse=True)
def clear_cache():
    cache.clear()


@pytest.fixture
def openai_provider() -> Provider:
    openai_provider = Provider(name="openai")
    openai_provider.save()
    return openai_provider


@pytest.fixture
def openai_realtime_builtin_model(openai_provider: Provider) -> RealtimeModel:
    """Builtin RealtimeModel row the validate_model_name registry check
    looks up for OpenAIRealtimeConfig.model_name == 'gpt-realtime-1.5'.

    Distinct from `openai_realtime_model` below, which belongs to the older,
    deprecated RealtimeConfig/RealtimeModel system and is unrelated to
    OpenAIRealtimeConfig.model_name validation.
    """
    return RealtimeModel.objects.create(
        name="gpt-realtime-1.5", provider=openai_provider, is_custom=False
    )


@pytest.fixture
def gpt_4o_llm(openai_provider: Provider) -> LLMModel:
    openai_provider = LLMModel(name="gpt-4o", llm_provider=openai_provider)
    openai_provider.save()
    return openai_provider


@pytest.fixture
def gpt_35_llm(openai_provider: Provider) -> LLMModel:
    openai_provider = LLMModel(name="gpt-3.5-turbo", llm_provider=openai_provider)
    openai_provider.save()
    return openai_provider


@pytest.fixture
def llm_config(gpt_4o_llm, default_org) -> LLMConfig:
    llm_config = LLMConfig(
        custom_name="MyGPT-4o",
        model=gpt_4o_llm,
        parameters={"temperature": 0.5},
        is_visible=True,
        org=default_org,
    )
    llm_config.save()
    return llm_config


@pytest.fixture
def default_agent_config(llm_config) -> DefaultAgentConfig:
    default_agent_config = DefaultAgentConfig(
        allow_delegation=False, memory=False, max_iter=25, llm_config=llm_config
    )
    default_agent_config.save()
    return default_agent_config


@pytest.fixture
def new_llm_config(gpt_4o_llm, default_org):
    llm_config = LLMConfig(
        model=gpt_4o_llm,
        parameters={"temperature": 0.9},
        is_visible=True,
        org=default_org,
    )
    llm_config.save()
    return llm_config


@pytest.fixture
def wikipedia_agent(
    gpt_4o_llm: LLMModel,
    llm_config: LLMConfig,
    default_org: Organization,
) -> Agent:
    agent = Agent(
        role="Wikipedia searcher",
        goal="Search in wikipedia and give short summary on what you found",
        backstory="You are an experienced wikipedia user",
        allow_delegation=True,
        memory=True,
        max_iter=25,
        llm_config=llm_config,
        fcm_llm_config=llm_config,
        org=default_org,
    )
    agent.save()

    return agent


@pytest.fixture
def embedding_model(openai_provider: Provider) -> EmbeddingModel:
    embedding = EmbeddingModel(
        name="text-embedding-3-small", embedding_provider=openai_provider
    )
    embedding.save()
    return embedding


@pytest.fixture
def embedding_config(embedding_model: EmbeddingModel, default_org) -> EmbeddingConfig:
    embedding_config = EmbeddingConfig(
        custom_name="MyEmbedder",
        model=embedding_model,
        parameters={"dimensions": 256},
        org=default_org,
    )
    embedding_config.save()
    return embedding_config


@pytest.fixture
def graph(default_org: Organization) -> Graph:
    return Graph.objects.create(name="test", org=default_org)


@pytest.fixture
def session_data(graph: Graph) -> dict:
    StartNode.objects.create(graph=graph, variables={})
    return {
        "graph_id": graph.pk,
        "variables": {
            "additionalProp1": "string",
            "additionalProp2": "string",
            "additionalProp3": "string",
        },
    }


@pytest.fixture
def session(graph: Graph, session_data: dict) -> Session:
    return SessionManagerService().create_session(
        graph,
        start_node=StartNode.objects.get(graph=graph),
        variables=session_data["variables"],
        trigger=TriggerSpec.manual(),
    )


class RecordingSandboxIntake:
    """Stands in for the sandbox HTTP intake (`POST /executions`): records every
    submitted body and answers with `status_code`. The real client runs over a
    mock transport, so a recorded body is the body that would go on the wire."""

    BASE_URL = "http://sandbox.test"

    def __init__(self, status_code: int = 202):
        self.status_code = status_code
        self.bodies: list[dict] = []
        # Set to raise instead of answering: the sandbox could not be reached at all,
        # which the transport reports as a raw httpx error rather than a ClientError.
        self.transport_error: Exception | None = None
        # The body of an error answer; the sandbox's own envelope when a test needs it.
        self.error_body: dict = {"detail": "rejected"}

    def client(self) -> SandboxExecutionClient:
        return SandboxExecutionClient(
            base_url=self.BASE_URL, transport=httpx.MockTransport(self._handle)
        )

    def _handle(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/executions"
        body = json.loads(request.content)
        self.bodies.append(body)
        if self.transport_error is not None:
            raise self.transport_error
        if self.status_code >= 400:
            return httpx.Response(self.status_code, json=self.error_body)
        return httpx.Response(
            self.status_code,
            json={"execution_id": body["execution_id"], "status": "pending"},
        )


@pytest.fixture
def sandbox_intake(monkeypatch) -> Generator[RecordingSandboxIntake, None, None]:
    """Replace the sandbox the run-python-code service submits to."""
    intake = RecordingSandboxIntake()
    monkeypatch.setattr(run_python_code_service, "SandboxExecutionClient", intake.client)
    yield intake


@pytest.fixture
def org_storage(monkeypatch):
    """Factory → `org_storage(org)` lets runs of `org` mint temporary storage accounts.

    Python, webhook-trigger and decision-table code always uses storage, so running it
    mints an account with the org's storage credential. That credential row and the
    persisted accounts stay real; only the storage server's account-creation call is
    faked.
    """
    # Access keys are unique per stored account, so every mint needs a fresh one.
    account_numbers = itertools.count()

    async def mint_temporary_service_account(org_creds, policy, expiration):
        return f"temporary-access-{next(account_numbers)}", "temporary-secret"

    monkeypatch.setattr(
        session_credential_service,
        "_mint_temporary_service_account",
        mint_temporary_service_account,
    )

    def provision(org: Organization) -> Organization:
        org_credential_store.save(org=org, access_key=f"org-access-{org.pk}", secret_key="org-secret")
        return org

    return provision


@pytest.fixture
def redis_client_mock() -> Generator[MagicMock, None, None]:
    redis_service = RedisService()
    mock_instance = MagicMock()
    mock_instance.publish.return_value = 2  # required_listeners == 2 in run_session
    # Pipelines (the spend ledger's check) answer like an empty Redis: no limits, no spend.
    mock_instance.pipeline.side_effect = fakeredis.FakeRedis(server=fakeredis.FakeServer()).pipeline
    with patch.object(redis_service, "_redis_client", mock_instance):
        yield mock_instance


@pytest.fixture
def fake_redis_client() -> Generator[MagicMock, None, None]:
    redis_mock = MagicMock()
    fake_redis_client = fakeredis.FakeRedis(server=fakeredis.FakeServer())
    with patch("redis.Redis", redis_mock):
        redis_mock.return_value = fake_redis_client
        yield fake_redis_client


@pytest.fixture
def mock_redis_service_async():
    with patch(
        "tables.services.redis_service_async.RedisServiceAsync", autospec=True
    ) as MockService:
        mock = MockService.return_value
        mock.connect = AsyncMock()
        mock.disconnect = AsyncMock()
        mock.async_subscribe = AsyncMock()
        mock.async_unsubscribe = AsyncMock()
        mock.async_publish = AsyncMock()
        mock.listen_to_channel = AsyncMock(return_value=None)
        yield mock


@pytest.fixture
def session_factory(db):
    def create_session(**kwargs):
        return Session.objects.create(**kwargs)

    return create_session


@pytest.fixture
def openai_realtime_model(openai_provider):
    realtime_model = RealtimeModel.objects.create(
        name="Test Realtime Model", provider=openai_provider
    )
    return realtime_model


def _make_secret(org, name, text):
    secret = Secret(org=org, name=name)
    secret_encryption.encrypt(text=text).write_to(secret)
    secret.save()
    return secret


@pytest.fixture
def openai_realtime_model_config(openai_realtime_model, default_org):
    # Create and return the `RealtimeModelConfig` instance
    config = RealtimeConfig.objects.create(
        custom_name="test",
        api_key_secret=_make_secret(
            default_org, "openai-realtime-model-config-key", "test"
        ),
        realtime_model=openai_realtime_model,
        org=default_org,
    )
    return config


@pytest.fixture
def realtime_transcription_model(openai_provider):
    return RealtimeTranscriptionModel.objects.create(
        name="whisper-1", provider=openai_provider
    )


@pytest.fixture
def realtime_transcription_config(realtime_transcription_model, default_org):
    return RealtimeTranscriptionConfig.objects.create(
        custom_name="test_realtime_transcription_config",
        realtime_transcription_model=realtime_transcription_model,
        api_key_secret=_make_secret(
            default_org, "realtime-transcription-config-key", "mock key"
        ),
        org=default_org,
    )


@pytest.fixture
def openai_realtime_provider_config(default_org):
    api_key_secret = Secret(org=default_org, name="test-openai-realtime-api-key")
    secret_encryption.encrypt(text="test").write_to(api_key_secret)
    api_key_secret.save()

    transcription_api_key_secret = Secret(
        org=default_org, name="test-openai-realtime-transcription-api-key"
    )
    secret_encryption.encrypt(text="test").write_to(transcription_api_key_secret)
    transcription_api_key_secret.save()

    return OpenAIRealtimeConfig.objects.create(
        custom_name="test_openai_realtime_config",
        api_key_secret=api_key_secret,
        model_name="gpt-realtime-1.5",
        transcription_model_name="whisper-1",
        transcription_api_key_secret=transcription_api_key_secret,
        org=default_org,
    )


@pytest.fixture
def wikipedia_agent_with_configured_realtime(
    wikipedia_agent, openai_realtime_provider_config
):
    RealtimeAgent.objects.create(
        agent=wikipedia_agent,
        openai_config=openai_realtime_provider_config,
    )

    return wikipedia_agent


@pytest.fixture
def python_tool_data():
    return {
        "id": 1,
        "python_code": {
            "id": 9,
            "code": "def main(user_id: int): return 'ok'",
            "entrypoint": "main",
            "global_kwargs": {"state": {"input": {"user_surname": "TestUser"}}},
        },
        "name": "python tool1",
        "description": "Get user name from id",
        "variables": [
            {
                "name": "user_id",
                "type": "integer",
                "description": "id of user",
                "input_type": "agent_input",
                "required": True,
                "default_value": None,
            },
        ],
    }


@pytest.fixture
def llm_config_data(embedding_model, gpt_4o_llm):
    return {
        "id": 386,
        "model": "gpt-4o",
        "custom_name": "quickstart",
        "temperature": 0.7,
        "top_p": None,
        "stop": None,
        "max_tokens": None,
        "presence_penalty": None,
        "frequency_penalty": None,
        "logit_bias": None,
        "seed": None,
        "logprobs": None,
        "top_logprobs": None,
        "base_url": None,
        "api_version": None,
        "timeout": None,
    }


@pytest.fixture
def realtime_config_data(openai_realtime_model_config):
    return {
        "id": 3,
        "model": "Test Realtime Model",
        "custom_name": "RealtimeTest",
    }


@pytest.fixture
def transcription_config_data(realtime_transcription_config):
    return {
        "id": 1,
        "model": "whisper-1",
        "custom_name": "TranscriptionModel",
    }


@pytest.fixture
def agent():
    return Agent.objects.create(role="tester", goal="goal1")


@pytest.fixture
def agents_map(agent):
    return {123: agent}


@pytest.fixture
def realtime_agent_data():
    return [
        {
            "id": 123,
            "voice": "alloy",
            "realtime_config": 3,
            "realtime_transcription_config": 1,
        }
    ]


@pytest.fixture
def agents_data():
    return [
        {
            "id": 679,
            "tools": {"python_tools": [], "configured_tools": []},
            "llm_config": None,
            "fcm_llm_config": None,
            "realtime_agent": 679,
            "entity_type": "Agent",
            "role": "Test",
            "goal": "Test",
            "backstory": "Test",
            "max_iter": 10,
            "max_rpm": 10,
            "max_execution_time": 60,
            "memory": True,
            "allow_delegation": True,
            "cache": True,
            "allow_code_execution": True,
            "max_retry_limit": 3,
            "respect_context_window": True,
            "default_temperature": 0.0,
            "tags": [],
        },
        {
            "id": 694,
            "tools": {"python_tools": [1], "configured_tools": []},
            "llm_config": 386,
            "fcm_llm_config": 386,
            "realtime_agent": 694,
            "entity_type": "Agent",
            "role": "Death Star operator",
            "goal": "Perform Death Star attacks on selected planets",
            "backstory": "Enjoying his work",
            "max_iter": 20,
            "max_rpm": 0,
            "max_execution_time": 0,
            "memory": True,
            "allow_delegation": False,
            "cache": False,
            "allow_code_execution": False,
            "max_retry_limit": 0,
            "respect_context_window": False,
            "default_temperature": 0.0,
            "tags": [],
        },
    ]


@pytest.fixture
def python_code() -> PythonCode:
    return PythonCode.objects.create(
        code="def main(): return 42",
        entrypoint="main",
        global_kwargs={},
    )


@pytest.fixture
def python_code_tool(python_code) -> PythonCodeTool:
    return PythonCodeTool.objects.create(
        name="MyTool",
        description="Test PythonCodeTool",
        variables=[],
        python_code=python_code,
        built_in=False,
    )


@pytest.fixture
def python_code_tool_config(python_code_tool, default_org) -> PythonCodeToolConfig:
    return PythonCodeToolConfig.objects.create(
        name="config1",
        tool=python_code_tool,
        configuration={"arg1": "value1", "arg2": 10},
        org=default_org,
    )


@pytest.fixture
def validator():
    return PythonCodeToolConfigValidator()


@pytest.fixture
def tool_config_field_int(db, python_code_tool):
    """Adds an integer user_input variable to the tool and returns the tool."""
    python_code_tool.variables = [
        {
            "name": "batch_size",
            "type": "integer",
            "description": "Size of the batch",
            "default_value": None,
            "input_type": "user_input",
            "required": True,
        }
    ]
    python_code_tool.save()
    return python_code_tool


@pytest.fixture
def existing_config(db, python_code_tool):
    """Creates an existing configuration entry."""
    return PythonCodeToolConfig.objects.create(
        name="production_config",
        tool=python_code_tool,
        configuration={"batch_size": 50},
    )
