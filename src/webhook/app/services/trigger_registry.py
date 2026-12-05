import re

from fastapi import Request
from loguru import logger
from src.shared.models import WebhookConfigData, WebhookTriggerConfigData

# A route a request can name: (trigger public id, trigger path) for /webhooks/<id>/<path>,
# (None, trigger path) for the one-segment /webhooks/<path> of a legacy trigger.
WebhookRoute = tuple[str | None, str]

# The only form of a public id in a URL: a UUID as 32 hex characters, no dashes.
_PUBLIC_ID_PATTERN = re.compile(r"[0-9a-f]{32}")


class AmbiguousWebhookPathError(Exception):
    """Raised when a requested route matches more than one served trigger.

    Public ids are unique and Django allows one live legacy trigger per path, so a config
    set never holds two triggers on one route. Should one arrive anyway, routing to either
    could check the request against the wrong trigger, so the request is refused until a
    later set resolves it.
    """

    def __init__(self, path: str, matched_ids: list[str]):
        self.path = path
        self.matched_ids = matched_ids
        super().__init__(
            f"Path '{path}' matches multiple served triggers "
            f"{matched_ids} -- refusing to guess which one owns this request."
        )


class UnregisteredWebhookPathError(Exception):
    """Raised when no served trigger answers on the requested path."""

    def __init__(self, path: str):
        self.path = path
        super().__init__(f"No webhook registered for path '{path}'.")


def _normalize_path(path: str | None) -> str:
    return (path or "").strip("/")


def _routes_of(config: WebhookTriggerConfigData) -> set[WebhookRoute]:
    """The routes a trigger answers on."""
    trigger_path = _normalize_path(config.path)
    routes: set[WebhookRoute] = {(config.public_id.lower(), trigger_path)}
    if config.legacy_path_route:
        routes.add((None, trigger_path))
    return routes


def _requested_route(path: str) -> WebhookRoute | None:
    """Parse the URL path after /webhooks/; None when it has neither form.

    A trigger path never contains "/", so one segment is always the legacy form and two
    are always <public id>/<path>. The id is compared case-insensitively.
    """
    segments = _normalize_path(path).split("/")
    if any(segment == "" for segment in segments):
        return None
    if len(segments) == 1:
        return (None, segments[0])
    if len(segments) == 2:
        public_id = segments[0].lower()
        if _PUBLIC_ID_PATTERN.fullmatch(public_id) is None:
            return None
        return (public_id, segments[1])
    return None


class TriggerRegistry:
    """The webhook triggers this service serves, and how a request path resolves to one.

    Holds exactly the last config set Django published. Applying a set and resolving a path
    are both synchronous, so on the one event loop a request is always checked against one
    whole set, never a half-applied one: a rotated secret, a trigger switched offline and a
    moved URL take effect together.
    """

    def __init__(self):
        self._configs: dict[str, WebhookTriggerConfigData] = {}
        self._has_full_config_set = False

    def has_full_config_set(self) -> bool:
        """Return whether a full config set from Django has been applied yet.

        Until then the registry is empty because nothing was synced, not because no
        webhook exists, so a missing path says nothing about the request.
        """
        return self._has_full_config_set

    def apply_config_set(self, config_set: WebhookConfigData) -> None:
        """Serve exactly the triggers of Django's full config set from now on.

        A trigger left out of the set stops answering (404); a changed one is served with
        its new secret, routes and allowed senders at once.
        """
        configs = {config.config_id: config for config in config_set.triggers}
        added = configs.keys() - self._configs.keys()
        removed = self._configs.keys() - configs.keys()
        self._configs = configs
        self._has_full_config_set = True
        if added:
            logger.info("Now serving webhook triggers {}", sorted(added))
        if removed:
            logger.info("No longer serving webhook triggers {}", sorted(removed))
        logger.debug("Webhook trigger configs applied; serving {}", sorted(configs))

    def resolve_by_path(self, path: str) -> tuple[str, WebhookTriggerConfigData]:
        """Resolve the URL path after /webhooks/ to the config id and trigger serving it.

        Routing uses the path alone, never the spoofable Host header:
        - `<public id>/<trigger path>` reaches the trigger with that public id (32 hex
          characters, any case) and that path; the id of another trigger, or this
          trigger's id with another path, reaches nothing;
        - `<trigger path>` reaches only a trigger with `legacy_path_route` set;
        - anything else (empty, an id in another form, three or more segments) reaches
          nothing.
        Surrounding slashes are ignored.

        Raises:
            UnregisteredWebhookPathError: No trigger answers on the route.
            AmbiguousWebhookPathError: More than one trigger answers on the route.
        """
        requested_path = _normalize_path(path)
        route = _requested_route(path)
        matches = (
            []
            if route is None
            else [
                (config_id, config)
                for config_id, config in self._configs.items()
                if route in _routes_of(config)
            ]
        )

        if len(matches) == 1:
            return matches[0]

        if len(matches) > 1:
            matched_ids = [config_id for config_id, _ in matches]
            logger.error(
                "Ambiguous webhook path '{}' matches multiple served triggers: {}",
                requested_path,
                matched_ids,
            )
            raise AmbiguousWebhookPathError(path=requested_path, matched_ids=matched_ids)

        raise UnregisteredWebhookPathError(path=requested_path)


def get_trigger_registry(request: Request) -> TriggerRegistry:
    """Return the registry the app created on startup."""
    return request.app.state.trigger_registry
