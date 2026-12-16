from django.test import override_settings

from rbac.access.catalog import build_catalog


@override_settings(DASHBOARD_ENABLED=True)
def test_catalog_lists_dashboard_when_enabled():
    codes = [entry["code"] for entry in build_catalog()["resource_types"]]
    assert "dashboard" in codes


@override_settings(DASHBOARD_ENABLED=False)
def test_catalog_hides_dashboard_when_disabled():
    codes = [entry["code"] for entry in build_catalog()["resource_types"]]
    assert "dashboard" not in codes
