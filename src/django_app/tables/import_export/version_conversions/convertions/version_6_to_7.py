from tables.import_export.enums import EntityType
from tables.import_export.version_conversions.base import VersionConverter


@VersionConverter.register(from_version=6)
def v6_to_v7(data: dict) -> dict:
    """
    v6 -> v7:
    - The webhook provider `localhost` is now `direct`: a trigger reached on the server's
      own public address, with no settings of its own. A v6 file never carried the
      localhost config's name or domain, so only the provider value changes.
    """
    for trigger in data.get(EntityType.WEBHOOK_TRIGGER, []):
        if trigger.get("provider_type") == "localhost":
            trigger["provider_type"] = "direct"
    return data
