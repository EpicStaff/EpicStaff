"""Contract of the stream carrying plugin market syncs to django_app.

Manager adds one tick on its schedule (`PLUGIN_MARKET_SYNC_TICK_REQUESTED_AT_FIELD`); the
django_app worker that reads it queues every market source that is due. django_app adds one
entry per queued source (`PLUGIN_MARKET_SYNC_SOURCE_ID_FIELD`, plus
`PLUGIN_MARKET_SYNC_REQUESTED_BY_FIELD` when a SuperAdmin asked for it), so each source syncs
as its own job. django_app reads the stream through one consumer group, so each entry is
handled by exactly one container.
"""

PLUGIN_MARKET_SYNC_STREAM = "plugin_market.sync_requests"
PLUGIN_MARKET_SYNC_CONSUMER_GROUP = "django-plugin-market-sync"
# An entry holds a tick, or a source to sync (with the requesting user's id when a person
# asked for it, without it when the schedule did).
PLUGIN_MARKET_SYNC_TICK_REQUESTED_AT_FIELD = "tick_requested_at"
PLUGIN_MARKET_SYNC_SOURCE_ID_FIELD = "source_id"
PLUGIN_MARKET_SYNC_REQUESTED_BY_FIELD = "requested_by"

# Approximate cap on the stream length: entries that were never consumed cannot pile up.
PLUGIN_MARKET_SYNC_STREAM_MAXLEN = 1000
