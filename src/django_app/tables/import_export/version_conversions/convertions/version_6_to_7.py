from tables.import_export.enums import EntityType
from tables.import_export.version_conversions.base import VersionConverter


@VersionConverter.register(from_version=6)
def v6_to_v7(data: dict) -> dict:
    """
    v6 -> v7:
    - A webhook trigger has no provider any more: every trigger is reached on the server's
      own public address. The `provider_type` key is dropped, whatever it held.
    - An agent has no function calling model any more, so the `fcm_llm_config` key of
      an agent is dropped.
    """
    for trigger in data.get(EntityType.WEBHOOK_TRIGGER, []):
        trigger.pop("provider_type", None)
    for agent_definition in data.get(EntityType.AGENT_DEFINITION, []):
        agent_definition.pop("fcm_llm_config", None)
    return data
