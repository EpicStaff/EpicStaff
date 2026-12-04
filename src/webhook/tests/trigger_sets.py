"""Hand a registry its triggers the way the service gets them: as Django's full config set."""

from app.services.trigger_registry import TriggerRegistry
from src.shared.models import WebhookConfigData, WebhookTriggerConfigData


def serve(registry: TriggerRegistry, *configs: WebhookTriggerConfigData) -> None:
    """Apply a config set of exactly `configs`; any trigger served before and not named stops."""
    registry.apply_config_set(WebhookConfigData(triggers=list(configs)))
