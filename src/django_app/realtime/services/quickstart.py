from tables.models.secret_models import Secret
from tables.models.user import User

from realtime.models import GeminiRealtimeConfig, OpenAIRealtimeConfig


class RealtimeQuickstartConfigs:
    """The voice config a quickstart bundle gets for OpenAI and Gemini, on the bundle's secret."""

    config_models = (OpenAIRealtimeConfig, GeminiRealtimeConfig)

    def create_configs(
        self, *, provider: str, secret: Secret, config_name: str, org_id: int, author: User | None
    ) -> list[OpenAIRealtimeConfig | GeminiRealtimeConfig]:
        if provider == "openai":
            return [
                OpenAIRealtimeConfig.objects.create(
                    custom_name=config_name,
                    api_key_secret=secret,
                    transcription_api_key_secret=secret,
                    org_id=org_id,
                    created_by=author,
                )
            ]
        if provider == "gemini":
            return [
                GeminiRealtimeConfig.objects.create(
                    custom_name=config_name,
                    api_key_secret=secret,
                    org_id=org_id,
                    created_by=author,
                )
            ]
        return []
