"""plugins 0024 adds who built a package, and the source the developer declares, to packages
stored before it: every existing row reads as not stated, and the declared-source rule holds
from then on."""

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from plugins.models import PluginPackage

BEFORE = [("plugins", "0023_market_source_internal_network")]
AFTER = [("plugins", "0024_package_market_build_origin")]


def _migrate(targets):
    MigrationExecutor(connection).migrate(targets)
    return MigrationExecutor(connection).loader.project_state(targets).apps


def _leaves():
    return MigrationExecutor(connection).loader.graph.leaf_nodes()


@pytest.mark.django_db(transaction=True)
def test_existing_packages_read_as_not_stated_and_the_declared_source_rule_holds():
    try:
        old_apps = _migrate(BEFORE)
        plugin = old_apps.get_model("plugins", "Plugin").objects.create(
            identifier="weather", name="Weather", description="Forecasts."
        )
        package_model = old_apps.get_model("plugins", "PluginPackage")
        for version, market_source_url in (("0.1.0", None), ("0.2.0", "https://market.example/epicstaff/")):
            package_model.objects.create(
                plugin=plugin,
                version=version,
                sha256="a" * 64,
                size=10,
                storage_key=f"weather/{version}",
                manifest={},
                trust="untrusted",
                signature_status="absent",
                market_source_url=market_source_url,
                review_state="approved",
                icon_bytes=b"",
                icon_media_type="image/svg+xml",
            )

        _migrate(AFTER)

        assert list(
            PluginPackage.objects.order_by("version").values_list(
                "version",
                "market_build_origin",
                "market_declared_source_repository",
                "market_declared_source_commit",
            )
        ) == [("0.1.0", None, None, None), ("0.2.0", None, None, None)]
        with pytest.raises(IntegrityError), transaction.atomic():
            PluginPackage.objects.filter(version="0.2.0").update(
                market_declared_source_repository="https://git.example/alice/weather",
                market_declared_source_commit="f" * 40,
            )
    finally:
        _migrate(_leaves())
