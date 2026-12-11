"""What an upload does with a manifest: refuses one outside this EpicStaff's permission catalog,
reports problems in the error envelope, and stores a valid one as parsed.

Each manifest rule itself is pinned by the plugin SDK's own manifest model tests."""

import copy

import pytest
from plugins.exceptions import InvalidPluginError
from plugins.models import Plugin

from tests.error_envelope import details_by_attr, error_codes
from tests.plugins_tests.conftest import upload_file
from tests.plugins_tests.package_builder import (
    BACKEND,
    GATED_NAVIGATION,
    SAMPLE_NAVIGATION,
    build_package,
    gated_menu_manifest,
    menu_manifest,
    sample_manifest,
)

READ_ONLY = {"action": "read", "description": "Open it.", "defaults": {"org_admin": True, "member": True, "viewer": True}}


def _manifest(backend=False, **changes):
    manifest = sample_manifest(**changes)
    if backend:
        manifest["backend"] = dict(BACKEND)
    return manifest


CATALOG_RULES = [
    ("unknown resource type", {"resource_type": "plugins", "actions": ["read"]}, "manifest.access[0].resource_type"),
    ("use is not an action of llm_configs", {"resource_type": "llm_configs", "actions": ["use"]}, "manifest.access[0].actions[0]"),
    ("organizations cannot be declared", {"resource_type": "organizations", "actions": ["create"]}, "manifest.access[0].resource_type"),
]


def _upload_locs(installation, superadmin, manifest) -> list[str]:
    data = build_package(manifest=copy.deepcopy(manifest))
    with pytest.raises(InvalidPluginError) as raised:
        installation.upload(upload_file(data), len(data), superadmin)
    return [loc for loc, messages in raised.value.detail.items() for _ in messages]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("declaration", "expected_loc"), [pytest.param(d, loc, id=name) for name, d, loc in CATALOG_RULES]
)
def test_access_must_fit_this_epicstaff_s_permission_catalog(installation, superadmin, declaration, expected_loc):
    manifest = _manifest(backend=True, access=[{**declaration, "reason": "Needed."}])

    assert _upload_locs(installation, superadmin, manifest) == [expected_loc]
    assert not Plugin.objects.exists()


@pytest.mark.django_db
def test_access_that_fits_the_catalog_is_accepted(installation, superadmin):
    manifest = _manifest(
        backend=True,
        access=[
            {"resource_type": "flows", "actions": ["read", "create", "update", "delete", "export", "use"], "reason": "Runs flows."},
            {"resource_type": "secrets", "actions": ["create", "use"], "reason": "Stores its key."},
        ],
    )
    data = build_package(manifest=manifest)

    package = installation.upload(upload_file(data), len(data), superadmin)

    assert [declaration["resource_type"] for declaration in package.manifest["access"]] == ["flows", "secrets"]


@pytest.mark.django_db
def test_the_upload_api_reports_manifest_problems_in_the_error_envelope(plugins_enabled, package_store, spa_root, superadmin_client):
    data = build_package(manifest=_manifest(id="admin", user_permissions=[{**READ_ONLY, "action": "update"}]))

    response = superadmin_client.post("/api/admin/plugins/packages/", {"file": upload_file(data)}, format="multipart")

    assert response.status_code == 400
    body = response.json()
    assert set(error_codes(body)) == {"invalid_plugin"}
    assert set(details_by_attr(body)) >= {"manifest.id", "manifest.user_permissions"}
    assert not Plugin.objects.exists()


@pytest.mark.django_db
def test_a_manifest_with_a_menu_round_trips(installation, superadmin):
    data = build_package(manifest=menu_manifest())

    package = installation.upload(upload_file(data), len(data), superadmin)

    # Stored as the model dumps it: an entry that names no permission says so.
    assert package.manifest["spa"] == {"entry": "index.html", "navigation": [{**item, "permission": None} for item in SAMPLE_NAVIGATION]}
    assert package.parsed_manifest.navigation_icon_paths == ("icons/forecast.svg", "icons/places.png")


@pytest.mark.django_db
def test_a_menu_entry_gated_on_a_declared_action_round_trips(installation, superadmin):
    data = build_package(manifest=gated_menu_manifest())

    package = installation.upload(upload_file(data), len(data), superadmin)

    assert package.manifest["spa"]["navigation"] == [{**GATED_NAVIGATION[0], "permission": None}, GATED_NAVIGATION[1]]
    assert [item.permission for item in package.parsed_manifest.spa.navigation] == [None, "delete"]
