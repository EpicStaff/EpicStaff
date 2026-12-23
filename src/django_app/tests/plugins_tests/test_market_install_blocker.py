"""market_install_blocker: the binding rule's verdict on an install from a market source, as both
the install and the Store read it. Pure: unsaved rows in, a blocker out."""

import pytest
from plugins.models import MarketSource, Plugin, PluginPackage
from plugins.packages.package_provenance import InstallBlocker, InstallBlockerCode, market_install_blocker

THIS_SOURCE = MarketSource(pk=1, name="This market", base_url="https://this.example/")
OTHER_SOURCE = MarketSource(pk=2, name="Other market", base_url="https://other.example/")
REMOVED_URL = "https://removed.example/"


def _plugin(source: MarketSource | None = None, *, removed: bool = False, installed: bool = True) -> Plugin:
    plugin = Plugin(identifier="weather", name="Weather", current_package_id=7 if installed else None)
    if source is not None:
        plugin.market_source = source
        plugin.market_source_url = source.base_url
    elif removed:
        plugin.market_source_url = REMOVED_URL
    return plugin


def _pending(source: MarketSource | None = None, *, removed: bool = False) -> PluginPackage:
    package = PluginPackage(version="0.2.0")
    if source is not None:
        package.market_source = source
        package.market_source_url = source.base_url
    elif removed:
        package.market_source_url = REMOVED_URL
    return package


@pytest.mark.parametrize(
    ("plugin", "pending", "expected"),
    [
        pytest.param(None, None, None, id="not installed, nothing waiting"),
        pytest.param(_plugin(THIS_SOURCE), None, None, id="installed from this source"),
        pytest.param(
            _plugin(OTHER_SOURCE),
            None,
            InstallBlocker(InstallBlockerCode.INSTALLED_FROM_OTHER_SOURCE, 2, "Other market", OTHER_SOURCE.base_url),
            id="installed from another source",
        ),
        pytest.param(
            _plugin(removed=True),
            None,
            InstallBlocker(InstallBlockerCode.INSTALLED_FROM_REMOVED_SOURCE, source_url=REMOVED_URL),
            id="installed from a removed source",
        ),
        pytest.param(
            _plugin(), None, InstallBlocker(InstallBlockerCode.INSTALLED_FROM_UPLOAD), id="installed from an upload"
        ),
        pytest.param(
            _plugin(installed=False),
            _pending(OTHER_SOURCE),
            InstallBlocker(InstallBlockerCode.REVIEW_PENDING_FROM_OTHER_SOURCE, 2, "Other market", OTHER_SOURCE.base_url),
            id="a package from another source waits",
        ),
        pytest.param(
            _plugin(installed=False),
            _pending(removed=True),
            InstallBlocker(InstallBlockerCode.REVIEW_PENDING_FROM_OTHER_SOURCE, source_url=REMOVED_URL),
            id="a package from a removed source waits",
        ),
        pytest.param(
            _plugin(installed=False),
            _pending(),
            InstallBlocker(InstallBlockerCode.REVIEW_PENDING_FROM_UPLOAD),
            id="an uploaded package waits",
        ),
        pytest.param(_plugin(installed=False), _pending(THIS_SOURCE), None, id="a package from this source waits"),
        pytest.param(_plugin(installed=False), None, None, id="known, never approved, nothing waiting"),
        pytest.param(
            _plugin(OTHER_SOURCE),
            _pending(THIS_SOURCE),
            InstallBlocker(InstallBlockerCode.INSTALLED_FROM_OTHER_SOURCE, 2, "Other market", OTHER_SOURCE.base_url),
            id="installed elsewhere wins over a package waiting from here",
        ),
    ],
)
def test_the_blocker_names_what_holds_the_identifier(plugin, pending, expected):
    assert market_install_blocker(plugin, pending, THIS_SOURCE.pk) == expected
