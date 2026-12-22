"""What a voice run uses: this app's part of the run walk in `tables.services.run_resources`."""

from types import MappingProxyType

from tables.services.run_admission import RunKind
from tables.services.run_resources import FollowChildren, FollowField

REALTIME_RUN_REFERENCES: tuple[FollowField | FollowChildren, ...] = (
    # Agents: an agent counts with its voice settings and their provider configs, for
    # every place it runs.
    FollowChildren("realtime.RealtimeAgentDefinition", "agent_definition"),
    FollowField("realtime.RealtimeAgentDefinition", "agent_definition"),
    FollowField("realtime.RealtimeAgentDefinition", "openai_config"),
    FollowField("realtime.RealtimeAgentDefinition", "elevenlabs_config"),
    FollowField("realtime.RealtimeAgentDefinition", "gemini_config"),
    FollowField("realtime.OpenAIRealtimeConfig", "api_key_secret"),
    FollowField("realtime.OpenAIRealtimeConfig", "transcription_api_key_secret"),
    FollowField("realtime.ElevenLabsRealtimeConfig", "api_key_secret"),
    FollowField("realtime.GeminiRealtimeConfig", "api_key_secret"),
    # Voice channels.
    FollowField("realtime.RealtimeChannel", "realtime_agent_definition"),
    FollowChildren("realtime.TwilioChannel", "channel"),
    FollowField("realtime.TwilioChannel", "auth_token_secret"),
)

REALTIME_RUN_START_MODELS = MappingProxyType(
    {
        RunKind.REALTIME: "agents.AgentDefinition",
        RunKind.VOICE_CHANNEL: "realtime.RealtimeChannel",
    }
)
