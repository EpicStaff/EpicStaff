"""Starting work as a plugin's service account when no request of the plugin's is running.

Registered as the plugin run scope (`tables.services.plugin_run_scope`) in
`PluginsConfig.ready()`.
"""

from collections.abc import Iterator
from contextlib import contextmanager

from plugins.identity.principals import (
    PluginServiceAccountPrincipal,
    service_account_principal_if_callable,
)
from plugins.ownership.request_scope import request_scope


class ServiceAccountRunScope:
    """Runs work as the plugin's service account, checked as if the plugin called now."""

    @contextmanager
    def run_as(
        self, plugin_identifier: str, org_id: int, *, person_id: int | None
    ) -> Iterator[PluginServiceAccountPrincipal | None]:
        principal = service_account_principal_if_callable(
            plugin_identifier, org_id, person_id=person_id
        )
        if principal is None:
            yield None
            return
        # A scope of its own, reset on the way out: a request running around this call has
        # one already (`PluginRequestScopeMiddleware`), which must not end up holding the plugin.
        with request_scope() as scope:
            scope.principal = principal
            yield principal
