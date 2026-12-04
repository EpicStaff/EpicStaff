"""Starting work as a plugin, for code in `tables` that must not import the plugins app.

The plugins app registers its `PluginRunScope` in `PluginsConfig.ready()`. Without one no
plugin can start work: `run_as_plugin` yields None.
"""

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from typing import Protocol

from rbac.access.principals import PinnedOrgPrincipal


class PluginRunScope(Protocol):
    """Makes a plugin the caller of the work started inside it."""

    def run_as(
        self, plugin_identifier: str, org_id: int, *, person_id: int | None
    ) -> AbstractContextManager[PinnedOrgPrincipal | None]:
        """Yield the principal the plugin would call with in `org_id` now, as the caller.

        Inside the block the principal is the caller run admission sees; the caller before
        it is restored on exit.

        Args:
            person_id: The person the plugin acts for, or None.

        Yields:
            None, with the caller unchanged, when the plugin could no longer call in `org_id`
            or act for `person_id`.
        """
        ...


_registered_scope: PluginRunScope | None = None


def register_plugin_run_scope(scope: PluginRunScope) -> None:
    """Make `scope` the one `run_as_plugin` uses, replacing any registered before."""
    global _registered_scope
    _registered_scope = scope


@contextmanager
def run_as_plugin(
    plugin_identifier: str, org_id: int, *, person_id: int | None
) -> Iterator[PinnedOrgPrincipal | None]:
    """Run the block as the plugin, through the registered `PluginRunScope.run_as`.

    Yields None when no scope is registered, so work a plugin started is refused when the
    plugins app is not installed.
    """
    if _registered_scope is None:
        yield None
        return
    with _registered_scope.run_as(plugin_identifier, org_id, person_id=person_id) as principal:
        yield principal
