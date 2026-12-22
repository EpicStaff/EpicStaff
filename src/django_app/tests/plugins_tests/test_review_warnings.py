"""The warnings next to a package's review, on a first install and on an upgrade alike."""

import pytest
from epicstaff_plugin.contracts.manifest import PluginManifest
from plugins.models import Trust
from plugins.packages.review import access_warnings, review_warnings

from tests.plugins_tests.conftest import mark_running, upload_file
from tests.plugins_tests.package_builder import backend_manifest, build_package, sample_files

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("plugins_enabled", "package_store", "spa_root")]

PACKAGES_URL = "/api/admin/plugins/packages/"
CODE_RUNNING_RESOURCES = ("flows", "tools", "venvs", "custom libraries")


def _declare(resource_type: str, *actions: str) -> dict:
    return {"resource_type": resource_type, "actions": ["read", *actions], "reason": "Runs the forecast."}


def _review(client, access: list[dict], **changes) -> dict:
    manifest = backend_manifest(access=access, **changes)
    data = build_package(sample_files(manifest), manifest=manifest)
    response = client.post(PACKAGES_URL, {"file": upload_file(data)}, format="multipart")
    assert response.status_code == 201, response.content
    return response.json()


def _summary(review: dict) -> dict[str, set[str]]:
    """Each warning code, beside the code-running resources its message names."""
    return {
        warning["code"]: {resource for resource in CODE_RUNNING_RESOURCES if resource in warning["message"]}
        for warning in review["warnings"]
        if warning["code"] != "untrusted_package"
    }


@pytest.mark.parametrize(
    ("access", "expected"),
    [
        ([_declare("flows", "create", "update")], {"runs_code_in_sandbox": {"flows"}, "flows_use_missing": {"flows"}}),
        ([_declare("flows", "use")], {"runs_code_in_sandbox": {"flows"}}),
        ([_declare("tools", "create")], {"runs_code_in_sandbox": {"tools"}}),
        (
            [_declare("venvs", "create"), _declare("custom_libraries", "update")],
            {"runs_code_in_sandbox": {"venvs", "custom libraries"}},
        ),
        (
            [_declare("flows", "create", "use"), _declare("tools", "update"), _declare("venvs", "update"),
             _declare("custom_libraries", "create")],
            {"runs_code_in_sandbox": set(CODE_RUNNING_RESOURCES)},
        ),
        ([_declare("flows")], {}),
        ([_declare("tools", "delete", "export"), _declare("venvs", "delete")], {}),
        ([_declare("files", "create")], {}),
    ],
    ids=[
        "flows_write_without_use",
        "flows_use",
        "tools_write",
        "venvs_and_custom_libraries",
        "all_four",
        "flows_read",
        "no_code_writes",
        "files_only",
    ],
)
def test_access_that_runs_code_in_the_sandbox_is_warned_about(superadmin_client, access, expected):
    assert _summary(_review(superadmin_client, access)) == expected


def test_an_upgrade_review_carries_the_warning_too(backend_plugin, superadmin_client):
    mark_running(backend_plugin(access=[_declare("flows")]))

    review = _review(superadmin_client, [_declare("flows", "use"), _declare("tools", "update")], version="0.3.0")

    expected = {"runs_code_in_sandbox": {"flows", "tools"}}
    assert review["is_upgrade"] is True
    assert _summary(review) == expected
    assert _summary(superadmin_client.get(f"{PACKAGES_URL}{review['id']}/review/").json()) == expected


WILDCARD_HOST = {"host": "*.open-meteo.com", "reason": "Fetches forecasts."}


@pytest.mark.parametrize(
    ("access", "hosts", "codes"),
    [
        ([_declare("flows", "create", "update")], [], ["runs_code_in_sandbox", "flows_use_missing"]),
        (
            [_declare("flows", "use"), _declare("tools", "create")],
            [WILDCARD_HOST],
            ["runs_code_in_sandbox", "wildcard_outbound_host"],
        ),
        ([_declare("flows")], [WILDCARD_HOST], ["wildcard_outbound_host"]),
        ([], [], []),
    ],
    ids=["flows_without_use", "flows_tools_and_wildcard", "wildcard_only", "nothing"],
)
def test_the_access_warnings_are_the_review_s_warnings_without_the_trust_one(access, hosts, codes):
    manifest = PluginManifest.model_validate(backend_manifest(access=access, outbound_hosts=hosts))

    warnings = access_warnings(manifest.access, manifest.outbound_hosts)

    assert [warning["code"] for warning in warnings] == codes
    assert review_warnings(manifest, Trust.TRUSTED) == warnings
    untrusted = review_warnings(manifest, Trust.UNTRUSTED)
    assert untrusted[0]["code"] == "untrusted_package"
    assert untrusted[1:] == warnings
