"""Turn a realtime chat into the session data the `realtime` service runs it on."""

from ai_models.services.config_parameters import llm_config_parameters
from ai_models.services.org_default_model_resolver import OrgDefaultModelResolver
from ai_models.utils.litellm_model_info import realtime_model_prices
from django.core.exceptions import ValidationError
from loguru import logger
from src.shared.models import PythonCodeToolData, RealtimeAgentChatData
from storage_credentials.exceptions import StorageCredentialError, TemporaryCredentialIssueError
from storage_credentials.services.session_credential_service import session_credential_service
from tables.services.converter_service import ConverterService

from realtime.models import (
    ElevenLabsRealtimeConfig,
    GeminiRealtimeConfig,
    OpenAIRealtimeConfig,
    RealtimeAgentChat,
)
from realtime.services.realtime_surface_service import RealtimeSurfaceService
from realtime.services.realtime_transcription_models import OPENAI_REALTIME_TRANSCRIPTION_MODELS


class RealtimeChatConverter:
    """Convert a `RealtimeAgentChat` snapshot into `RealtimeAgentChatData`.

    The agent's LLM config and its surfaces' tools go through `ConverterService`, as a
    flow's do.
    """

    def __init__(self, converter_service: ConverterService):
        self.converter_service = converter_service
        self.realtime_surface_service = RealtimeSurfaceService(converter_service=converter_service)

    def convert(
        self, rt_agent_chat: RealtimeAgentChat, user_id: int | None = None
    ) -> RealtimeAgentChatData:
        """Build the session data the `realtime` service runs the chat on.

        Mints temporary storage credentials when a tool of the agent uses storage and the
        agent has files attached.

        Raises:
            ValidationError: The chat's snapshot has no provider config with an API key.
            TemporaryCredentialIssueError: The storage credentials could not be minted.
        """
        ad = rt_agent_chat.rt_agent_definition.agent_definition.fill_with_defaults()
        llm_config = ad.resolve_llm_config(
            OrgDefaultModelResolver(ad.org_id, roles=(ad.default_model_role,)), org_id=ad.org_id
        )

        surface_resolution = self.realtime_surface_service.resolve(ad)

        # Resolve provider-specific fields from the active config FK snapshot
        rt_model_name = None
        rt_api_key_secret_id = None
        rt_base_url = None
        rt_provider = None
        transcript_model_name = None
        transcript_api_key_secret_id = None

        if rt_agent_chat.openai_config_id is not None:
            cfg: OpenAIRealtimeConfig = rt_agent_chat.openai_config
            rt_provider = "openai"
            rt_model_name = cfg.model_name
            rt_api_key_secret_id = cfg.api_key_secret_id
            rt_base_url = cfg.base_url
            transcript_model_name = cfg.transcription_model_name
            # A row saved before the allowed set was enforced, or imported, may hold a model
            # OpenAI refuses for a voice session, which would make it reject the whole
            # session.update. Such a session transcribes with the realtime service's default.
            # A config with its own base_url talks to an OpenAI-compatible server that may
            # accept other models, so its model is passed through unchanged.
            if (
                not rt_base_url
                and transcript_model_name
                and transcript_model_name not in OPENAI_REALTIME_TRANSCRIPTION_MODELS
            ):
                logger.warning(
                    "OpenAI realtime config {} holds transcription model {!r}, which a voice "
                    "session does not support; the session uses the default model",
                    cfg.pk,
                    transcript_model_name,
                )
                transcript_model_name = None
            transcript_api_key_secret_id = cfg.transcription_api_key_secret_id
        elif rt_agent_chat.elevenlabs_config_id is not None:
            cfg: ElevenLabsRealtimeConfig = rt_agent_chat.elevenlabs_config
            rt_provider = "elevenlabs"
            rt_model_name = cfg.model_name
            rt_api_key_secret_id = cfg.api_key_secret_id
        elif rt_agent_chat.gemini_config_id is not None:
            cfg: GeminiRealtimeConfig = rt_agent_chat.gemini_config
            rt_provider = "gemini"
            rt_model_name = cfg.model_name
            rt_api_key_secret_id = cfg.api_key_secret_id

        if rt_provider is None or rt_model_name is None or rt_api_key_secret_id is None:
            raise ValidationError(
                f"RealtimeAgentChat ID {rt_agent_chat.pk} has no resolvable "
                "provider config (openai_config, elevenlabs_config, and "
                "gemini_config are all null on this session snapshot, or the "
                "active config has no api_key_secret assigned) — cannot build "
                "realtime session data. The referenced provider config was "
                "likely deleted after this chat was created."
            )

        # The LLM config is where the user sets temperature; the agent's
        # default_temperature only covers an LLM config that leaves it unset.
        # Read through the catalog like every run path, so a config whose settings the
        # model no longer accepts refuses the session.
        llm_temperature = (
            llm_config_parameters(llm_config).get("temperature") if llm_config is not None else None
        )
        temperature = ad.default_temperature if llm_temperature is None else llm_temperature

        rt_agent_chat_data = RealtimeAgentChatData(
            role=ad.name,
            goal=ad.description or "assist the user",
            backstory=ad.instructions or "You are a helpful voice assistant",
            org_id=ad.org_id,
            user_id=user_id,
            rt_agent_definition_id=rt_agent_chat.rt_agent_definition_id,
            knowledge_collection_id=surface_resolution.knowledge_collection_id,
            rag_type_id=surface_resolution.rag_type_id,
            rag_search_config=surface_resolution.rag_search_config,
            rag_embedder_api_key_secret_id=surface_resolution.rag_embedder_api_key_secret_id,
            rag_llm_api_key_secret_id=surface_resolution.rag_llm_api_key_secret_id,
            rag_embedder_extra_headers=surface_resolution.rag_embedder_extra_headers,
            rag_llm_extra_headers=surface_resolution.rag_llm_extra_headers,
            rag_embedder_connection=surface_resolution.rag_embedder_connection,
            rag_embedder_parameters=surface_resolution.rag_embedder_parameters,
            rag_llm_connection=surface_resolution.rag_llm_connection,
            rag_llm_parameters=surface_resolution.rag_llm_parameters,
            rag_embedder_main_secret_argument=surface_resolution.rag_embedder_main_secret_argument,
            rag_llm_main_secret_argument=surface_resolution.rag_llm_main_secret_argument,
            llm=self.converter_service.convert_llm_config_to_pydantic(llm_config),
            memory=False,
            tools=surface_resolution.tools,
            rt_model_name=rt_model_name,
            rt_model_prices=realtime_model_prices(rt_provider, rt_model_name),
            rt_api_key_secret_id=rt_api_key_secret_id,
            rt_base_url=rt_base_url,
            transcript_model_name=transcript_model_name,
            transcript_api_key_secret_id=transcript_api_key_secret_id,
            temperature=temperature,
            connection_key=rt_agent_chat.connection_key,
            wake_word=rt_agent_chat.wake_word,
            stop_prompt=rt_agent_chat.stop_prompt,
            language=rt_agent_chat.language,
            voice_recognition_prompt=rt_agent_chat.voice_recognition_prompt,
            voice=rt_agent_chat.voice,
            input_audio_format=rt_agent_chat.input_audio_format,
            output_audio_format=rt_agent_chat.output_audio_format,
            rt_provider=rt_provider,
        )

        # Check if any tools require storage and mint credentials if needed
        try:
            union_allowed_paths = set()
            needs_storage = False

            for tool in surface_resolution.tools:
                tool_data = tool.data
                if isinstance(tool_data, PythonCodeToolData) and tool_data.python_code.use_storage:
                    needs_storage = True
                    if tool_data.python_code.storage_allowed_paths:
                        union_allowed_paths.update(tool_data.python_code.storage_allowed_paths)

            if needs_storage and not union_allowed_paths:
                # A realtime chat has no folder of its own, so nothing can be
                # granted: start the chat without an account. The realtime
                # service answers a storage tool call with a clear error.
                logger.warning(
                    "Realtime chat {} has storage tools but no attached files; "
                    "starting without storage credentials",
                    rt_agent_chat.id,
                )
            elif needs_storage:
                rt_agent_chat_data.storage_credentials = (
                    session_credential_service.issue_for_realtime_chat(
                        realtime_agent_chat=rt_agent_chat,
                        storage_allowed_paths=list(union_allowed_paths),
                        org_id=ad.org_id,
                    )
                )
        except StorageCredentialError:
            # Already a coded storage error, such as a missing org credential.
            raise
        except Exception as error:
            logger.exception(
                "Failed to mint temporary storage credentials for realtime chat {}: {}",
                rt_agent_chat.id,
                error,
            )
            raise TemporaryCredentialIssueError() from error

        return rt_agent_chat_data
