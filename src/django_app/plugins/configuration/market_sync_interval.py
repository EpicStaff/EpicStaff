"""How often each market source syncs in the background (`PLUGINS_MARKET_SYNC_INTERVAL_MINUTES`)."""

from datetime import timedelta

from django.conf import settings

from plugins.configuration.limits import positive_integer

MIN_MARKET_SYNC_INTERVAL_MINUTES = 5
MAX_MARKET_SYNC_INTERVAL_MINUTES = 1440


def market_sync_interval_minutes(value: object) -> int | None:
    """Return `value` as minutes when it is a whole number from 5 to 1440, else None.

    Not below 5: manager ticks every 5 minutes, so a shorter interval would not sync any sooner.
    """
    minutes = positive_integer(value)
    if minutes is None or not (
        MIN_MARKET_SYNC_INTERVAL_MINUTES <= minutes <= MAX_MARKET_SYNC_INTERVAL_MINUTES
    ):
        return None
    return minutes


def market_sync_interval() -> timedelta:
    """The time from the end of a source's sync to its next scheduled one.

    The plugins.E015 start-up check refuses a value outside 5-1440 while plugins are on, and
    nothing syncs while they are off, so this never sees one.
    """
    return timedelta(
        minutes=market_sync_interval_minutes(settings.PLUGINS_MARKET_SYNC_INTERVAL_MINUTES)
    )
