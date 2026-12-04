"""Named sender ranges a webhook trigger's allowed-senders list can use as `preset:<name>`.

Telegram publishes the networks its webhook requests come from at
https://core.telegram.org/bots/webhooks. The ranges here are updated with EpicStaff
releases and are never fetched at runtime: a trigger stores the preset's name, and Django
expands it every time it sends the trigger's config to the webhook service.
"""

SOURCE_PRESETS: dict[str, list[str]] = {
    "telegram": ["149.154.160.0/20", "91.108.4.0/22"],
}
