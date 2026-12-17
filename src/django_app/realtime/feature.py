from django.conf import settings


def realtime_enabled() -> bool:
    """Whether voice is switched on (`REALTIME_ENABLED`).

    Read on every call, not once in `ready()`: the shared mechanisms the realtime app
    registers with are told to ask it when they serve a request.
    """
    return settings.REALTIME_ENABLED
