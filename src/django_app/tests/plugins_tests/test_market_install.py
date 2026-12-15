"""Installing a plugin from the Store: the release resolved from the stored listing, the download
checked against the index, trust from the source's pinned keys only, the identifier rules, the
binding at approval, and the gate on the route."""

import base64
from datetime import timedelta

import httpx
import pytest
from epicstaff_plugin.signing import generate_secret_key, sign_package
from plugins.exceptions import MarketError
from plugins.market.market_install_service import MarketInstallService
from plugins.market.market_sync_service import MarketSyncService
from plugins.models import (
    MarketListing,
    MarketSource,
    MarketSourceKey,
    Plugin,
    PluginPackage,
    PluginState,
    ReviewState,
)
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.test import APIClient

from tests.plugins_tests.conftest import upload_file
from tests.plugins_tests.tls_certificates import CertificateAuthority
from tests.plugins_tests.market_helpers import (  # noqa: F401
    run_sync,
    MARKET_NAME,
    MARKET_URL,
    flip_one_byte,
    market,
    market_key,
    market_server,
    package_path,
    revoke,
)
from tests.plugins_tests.package_builder import (
    backend_manifest,
    build_package,
    contents_for,
    sample_files,
    sample_manifest,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("plugins_enabled", "package_store", "spa_root")]

SOURCES_URL = "/api/admin/plugin-market-sources/"
STORE_URL = "/api/plugin-store/"
INSTALL_URL = "/api/admin/plugin-store/install/"
PACKAGES_URL = "/api/admin/plugins/packages/"
PLUGINS_URL = "/api/admin/plugins/"
DESIRED_STATE_URL = "/api/plugin-nodes/self/desired-state/"
WEATHER_PACKAGE = package_path("weather", "0.1.0")


@pytest.fixture
def source_id(superadmin_client, market_server, market_key):
    """The market added as a source, its key pinned; nothing synced yet."""
    response = superadmin_client.post(
        SOURCES_URL, {"url": MARKET_URL, "public_key": market_key.public_key.to_text()}, format="json"
    )
    assert response.status_code == 201
    return response.json()["id"]


@pytest.fixture
def weather_listed(superadmin_client, market, source_id):
    """Weather 0.1.0 published by the market and synced into the store; the source's id."""
    market.publish("weather", "0.1.0")
    _sync(superadmin_client, source_id)
    return source_id


@pytest.fixture
def other_source(db):
    """A second source, added straight to the database: the id rules only read its name."""
    return MarketSource.objects.create(
        base_url="https://other.example/", name="Other market", market_document={"name": "Other market"}
    )


def _sync(client, source_id):
    run_sync(source_id)
    response = client.get(f"{SOURCES_URL}{source_id}/")
    assert response.status_code == 200
    assert response.json()["sync"]["status"] == "ok", response.json()["sync"]


def _install(client, source_id, plugin_identifier="weather", version="0.1.0"):
    return client.post(
        INSTALL_URL,
        {"source_id": source_id, "plugin_identifier": plugin_identifier, "version": version},
        format="json",
    )


def _store(client):
    response = client.get(STORE_URL)
    assert response.status_code == 200, response.content
    return response.json()


def _approve(client, package_id):
    return client.post(f"{PACKAGES_URL}{package_id}/approve/", {}, format="json")


def _nothing_stored(package_store):
    return (Plugin.objects.count(), PluginPackage.objects.count(), package_store.objects) == (0, 0, {})


def _package_requests(market_server, path=WEATHER_PACKAGE):
    return market_server.requested_names.count(path)


# ---- a good install ----


def test_installing_opens_the_review_trusted_by_the_source_s_pinned_key(
    superadmin_client, weather_listed, market, market_key, market_server, package_store
):
    response = _install(superadmin_client, weather_listed)

    assert response.status_code == 201
    review = response.json()
    assert (review["plugin_identifier"], review["version"], review["review_state"]) == ("weather", "0.1.0", "pending")
    assert (review["trust"], review["signature"]) == ("trusted", "valid")
    assert review["signer"] == {"key_name": MARKET_NAME, "key_id": market_key.public_key.display_id}
    assert review["market_source"] == {"id": weather_listed, "name": MARKET_NAME, "url": MARKET_URL}
    assert not any(warning["code"] == "untrusted_package" for warning in review["warnings"])
    package = PluginPackage.objects.get(pk=review["id"])
    assert package.signer_public_key == market_key.public_key.to_text()
    assert (package.market_source_id, package.market_source_url) == (weather_listed, MARKET_URL)
    assert list(package_store.objects.values()) == [market.read(WEATHER_PACKAGE)]
    assert _package_requests(market_server) == 1


def test_a_version_with_build_metadata_installs_the_listed_version(superadmin_client, weather_listed):
    response = _install(superadmin_client, weather_listed, version="0.1.0+build.7")

    assert response.status_code == 201
    assert response.json()["version"] == "0.1.0"


def test_a_sync_during_the_download_does_not_change_what_the_package_is_checked_against(
    superadmin_client, weather_listed, market, market_key, market_server
):
    original = market.read(WEATHER_PACKAGE)

    def republish_and_sync_then_answer(request):
        changed = sample_manifest(name="Weather", description="A different build of the same version.")
        market.replace_package(build_package(manifest=changed, signed_with=market_key))
        MarketSyncService().sync(MarketSource.objects.get(pk=weather_listed), actor=None)
        return httpx.Response(200, content=original)

    market_server.answers[WEATHER_PACKAGE] = republish_and_sync_then_answer

    response = _install(superadmin_client, weather_listed)

    assert response.status_code == 201
    assert PluginPackage.objects.get().sha256 != MarketSource.objects.get().listings.get().entry["versions"][0][
        "package"
    ]["sha256"]


WEATHER_REPOSITORY = "https://git.example/open-skies/weather"
WEATHER_COMMIT = "0123456789abcdef0123456789abcdef01234567"


@pytest.mark.parametrize("visibility", ["private", "public", None])
def test_the_review_says_whether_the_listing_built_the_package_from_a_public_or_private_repository(
    superadmin_client, market, source_id, visibility
):
    market.publish("weather", "0.1.0", repository=WEATHER_REPOSITORY, commit=WEATHER_COMMIT, visibility=visibility)
    _sync(superadmin_client, source_id)

    response = _install(superadmin_client, source_id)

    assert response.status_code == 201
    assert response.json()["market_source_visibility"] == visibility
    assert PluginPackage.objects.get().market_source_visibility == visibility
    review = superadmin_client.get(f"{PACKAGES_URL}{response.json()['id']}/review/").json()
    assert review["market_source_visibility"] == visibility


def test_the_visibility_is_the_one_listed_when_the_install_was_clicked(
    superadmin_client, market, market_server, source_id
):
    market.publish("weather", "0.1.0", repository=WEATHER_REPOSITORY, commit=WEATHER_COMMIT, visibility="private")
    _sync(superadmin_client, source_id)
    package = market.read(WEATHER_PACKAGE)

    def make_public_and_sync_then_answer(request):
        def change(index):
            index["plugins"][0]["versions"][0]["source"]["visibility"] = "public"

        market.republish("index", change)
        MarketSyncService().sync(MarketSource.objects.get(pk=source_id), actor=None)
        return httpx.Response(200, content=package)

    market_server.answers[WEATHER_PACKAGE] = make_public_and_sync_then_answer

    response = _install(superadmin_client, source_id)

    assert response.status_code == 201
    assert MarketListing.objects.get().entry["versions"][0]["source"]["visibility"] == "public"
    assert PluginPackage.objects.get().market_source_visibility == "private"


DECLARED_REPOSITORY = "https://git.example/alice/weather"
DECLARED_COMMIT = "fedcba9876543210fedcba9876543210fedcba98"
DECLARED_SOURCE = {"repository": DECLARED_REPOSITORY, "commit": DECLARED_COMMIT}

# (how the market lists the version, the build origin and declared source the package keeps)
BUILD_LISTINGS = {
    "built by the market": (
        {"repository": WEATHER_REPOSITORY, "commit": WEATHER_COMMIT, "built_by": "market"},
        "market",
        None,
    ),
    "built by the developer, source declared": (
        {"built_by": "developer", "declared_repository": DECLARED_REPOSITORY, "declared_commit": DECLARED_COMMIT},
        "developer",
        DECLARED_SOURCE,
    ),
    "built by the developer, nothing declared": ({"built_by": "developer"}, "developer", None),
    "not stated": ({"repository": WEATHER_REPOSITORY, "commit": WEATHER_COMMIT}, None, None),
}


@pytest.mark.parametrize(("listing", "build_origin", "declared_source"), BUILD_LISTINGS.values(), ids=BUILD_LISTINGS)
def test_the_package_keeps_who_built_it_and_the_source_the_developer_declares_as_listed(
    superadmin_client, market, source_id, listing, build_origin, declared_source
):
    market.publish("weather", "0.1.0", **listing)
    _sync(superadmin_client, source_id)

    response = _install(superadmin_client, source_id)

    assert response.status_code == 201, response.content
    stored = PluginPackage.objects.get()
    assert stored.market_build_origin == build_origin
    assert (stored.market_declared_source_repository, stored.market_declared_source_commit) == (
        (declared_source["repository"], declared_source["commit"]) if declared_source else (None, None)
    )
    review = superadmin_client.get(f"{PACKAGES_URL}{response.json()['id']}/review/").json()
    assert (review["market_build_origin"], review["market_declared_source"]) == (build_origin, declared_source)
    assert (response.json()["market_build_origin"], response.json()["market_declared_source"]) == (
        build_origin,
        declared_source,
    )


def test_who_built_the_package_is_the_one_listed_when_the_install_was_clicked(
    superadmin_client, market, market_server, source_id
):
    market.publish("weather", "0.1.0", repository=WEATHER_REPOSITORY, commit=WEATHER_COMMIT, built_by="market")
    _sync(superadmin_client, source_id)
    package = market.read(WEATHER_PACKAGE)

    def relist_as_developer_built_and_sync_then_answer(request):
        def change(index):
            version = index["plugins"][0]["versions"][0]
            version.pop("source")
            version["build"] = {"by": "developer", "declared_source": DECLARED_SOURCE}

        market.republish("index", change)
        MarketSyncService().sync(MarketSource.objects.get(pk=source_id), actor=None)
        return httpx.Response(200, content=package)

    market_server.answers[WEATHER_PACKAGE] = relist_as_developer_built_and_sync_then_answer

    response = _install(superadmin_client, source_id)

    assert response.status_code == 201
    assert MarketListing.objects.get().entry["versions"][0]["build"]["by"] == "developer"
    stored = PluginPackage.objects.get()
    assert (stored.market_build_origin, stored.market_declared_source_repository) == ("market", None)


@pytest.mark.parametrize(
    ("build_origin", "repository", "commit"),
    [
        ("market", DECLARED_REPOSITORY, DECLARED_COMMIT),
        (None, DECLARED_REPOSITORY, DECLARED_COMMIT),
        ("developer", DECLARED_REPOSITORY, None),
        ("developer", None, DECLARED_COMMIT),
    ],
    ids=["with a market build", "with no build stated", "repository alone", "commit alone"],
)
def test_the_database_refuses_a_declared_source_the_protocol_does_not_allow(
    superadmin_client, weather_listed, build_origin, repository, commit
):
    package_id = _install(superadmin_client, weather_listed).json()["id"]

    with pytest.raises(IntegrityError), transaction.atomic():
        PluginPackage.objects.filter(pk=package_id).update(
            market_build_origin=build_origin,
            market_declared_source_repository=repository,
            market_declared_source_commit=commit,
        )


# ---- trust comes from the source's pinned keys, and only for this install ----


def test_the_market_key_makes_only_the_install_trusted_not_an_upload_of_the_same_package(
    superadmin_client, weather_listed, market, market_key, trusts_release_key, settings
):
    assert all(market_key.public_key.to_text() not in entry for entry in settings.PLUGINS_TRUSTED_SIGNING_KEYS)
    installed = _install(superadmin_client, weather_listed).json()
    assert installed["trust"] == "trusted"
    assert superadmin_client.post(f"{PACKAGES_URL}{installed['id']}/reject/").status_code == 204

    uploaded = superadmin_client.post(
        PACKAGES_URL, {"file": upload_file(market.read(WEATHER_PACKAGE))}, format="multipart"
    ).json()

    assert (uploaded["trust"], uploaded["signature"]) == ("untrusted", "unknown_key")
    assert (uploaded["market_source"], uploaded["market_source_visibility"]) == (None, None)
    assert (uploaded["market_build_origin"], uploaded["market_declared_source"]) == (None, None)
    assert PluginPackage.objects.get(pk=uploaded["id"]).signer_public_key is None


def test_a_package_signed_only_with_a_key_the_deployment_trusts_is_refused(
    superadmin_client, source_id, market, market_server, package_store, trusts_release_key
):
    market.publish("weather", "0.1.0")
    market.replace_package(build_package(manifest=sample_manifest(), signed_with=trusts_release_key))
    _sync(superadmin_client, source_id)

    response = _install(superadmin_client, source_id)

    assert response.status_code == 502
    assert response.json()["errors"][0]["code"] == "market_package_untrusted"
    assert trusts_release_key.public_key.display_id in response.json()["errors"][0]["detail"]
    assert _nothing_stored(package_store)
    assert _store(superadmin_client)["results"][0]["installed"] is None


@pytest.mark.parametrize("signer", ["unsigned", "another key"])
def test_a_package_unsigned_or_signed_with_a_key_the_source_does_not_pin_is_refused_and_audited(
    superadmin_client, source_id, market, market_server, package_store, log_messages, signer
):
    market.publish("weather", "0.1.0")
    other = generate_secret_key()
    market.replace_package(
        build_package(manifest=sample_manifest(), signed_with=None if signer == "unsigned" else other)
    )
    _sync(superadmin_client, source_id)

    response = _install(superadmin_client, source_id)

    assert response.status_code == 502
    body = response.json()
    assert body["errors"][0]["code"] == "market_package_untrusted"
    expected = "is not signed" if signer == "unsigned" else f"is signed with key {other.public_key.display_id}"
    assert expected in body["errors"][0]["detail"]
    assert _nothing_stored(package_store)
    assert any(
        line.startswith("plugins.market.install_refused actor=") and line.endswith("code=market_package_untrusted")
        for line in log_messages
    )


def test_a_signature_by_a_pinned_key_that_does_not_verify_is_an_invalid_signature(
    superadmin_client, source_id, market, market_key, package_store
):
    market.publish("weather", "0.1.0")
    files = sample_files()
    lines = sign_package(contents_for(files), "weather", "0.1.0", market_key).splitlines()
    raw = bytearray(base64.b64decode(lines[1]))
    raw[-1] ^= 0x01
    lines[1] = base64.b64encode(bytes(raw)).decode()
    market.replace_package(build_package(files, signature="\n".join(lines) + "\n"))
    _sync(superadmin_client, source_id)

    response = _install(superadmin_client, source_id)

    assert response.status_code == 400
    assert response.json()["errors"][0]["code"] == "invalid_signature"
    assert _nothing_stored(package_store)


# ---- the download must be the listed file ----


def test_a_package_with_another_sha256_of_the_same_length_is_a_mismatch(
    superadmin_client, weather_listed, market, market_server, package_store
):
    market_server.answers[WEATHER_PACKAGE] = httpx.Response(200, content=flip_one_byte(market.read(WEATHER_PACKAGE)))

    response = _install(superadmin_client, weather_listed)

    assert response.status_code == 502
    assert response.json()["errors"][0]["code"] == "market_package_mismatch"
    assert "its sha256 is" in response.json()["errors"][0]["detail"]
    assert _nothing_stored(package_store)


def test_a_content_length_above_the_listed_size_is_refused_before_the_body_is_read(
    superadmin_client, weather_listed, market, market_server, package_store
):
    data = market.read(WEATHER_PACKAGE)
    chunks_read = []

    def body():
        chunks_read.append(1)
        yield data + b"x"

    market_server.answers[WEATHER_PACKAGE] = httpx.Response(
        200, headers={"Content-Length": str(len(data) + 1)}, content=body()
    )

    response = _install(superadmin_client, weather_listed)

    assert response.status_code == 502
    assert response.json()["errors"][0]["code"] == "market_package_mismatch"
    assert f"more than {len(data)} bytes" in response.json()["errors"][0]["detail"]
    assert chunks_read == []
    assert _nothing_stored(package_store)


@pytest.mark.parametrize("extra", [1, -1], ids=["one byte more", "one byte less"])
def test_a_streamed_package_longer_or_shorter_than_the_listed_size_is_a_mismatch(
    superadmin_client, weather_listed, market, market_server, package_store, extra
):
    data = market.read(WEATHER_PACKAGE)
    served = data + b"x" if extra > 0 else data[:-1]

    def body():
        yield served

    market_server.answers[WEATHER_PACKAGE] = httpx.Response(200, content=body())

    response = _install(superadmin_client, weather_listed)

    assert response.status_code == 502
    assert response.json()["errors"][0]["code"] == "market_package_mismatch"
    assert "size" in response.json()["errors"][0]["detail"]
    assert _nothing_stored(package_store)


@pytest.mark.parametrize(
    ("listed_size", "expected_code"),
    [(1024 * 1024 + 1, "package_too_large"), (1024 * 1024, "market_package_mismatch")],
    ids=["one byte above the cap", "at the cap"],
)
def test_a_listed_size_above_the_package_cap_is_refused_without_downloading(
    superadmin_client, source_id, market, market_server, settings, package_store, listed_size, expected_code
):
    settings.PLUGINS_MAX_PACKAGE_MB = 1
    market.publish("weather", "0.1.0")

    def change(index):
        index["plugins"][0]["versions"][0]["package"]["size"] = listed_size

    market.republish("index", change)
    _sync(superadmin_client, source_id)

    response = _install(superadmin_client, source_id)

    assert response.json()["errors"][0]["code"] == expected_code
    assert _package_requests(market_server) == (0 if expected_code == "package_too_large" else 1)
    assert _nothing_stored(package_store)


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


@pytest.mark.parametrize(
    ("seconds", "message"),
    [
        (239, f"{MARKET_URL}{WEATHER_PACKAGE} did not answer in time (timed out)."),
        (241, f"{MARKET_URL}{WEATHER_PACKAGE} took longer than 240 seconds to download."),
    ],
    ids=["a read timing out within the 240 seconds", "past the 240 seconds"],
)
def test_a_package_download_has_240_seconds_in_all(
    weather_listed, market_server, installation, superadmin, package_store, log_messages, seconds, message
):
    clock = FakeClock()

    def slow_package(request):
        clock.now += seconds
        raise httpx.ReadTimeout("timed out")

    market_server.answers[WEATHER_PACKAGE] = slow_package

    with pytest.raises(MarketError) as raised:
        MarketInstallService(installation, clock=clock).install(weather_listed, "weather", "0.1.0", superadmin)

    assert (raised.value.default_code, raised.value.message) == ("market_unreachable", message)
    assert _nothing_stored(package_store)
    assert any(line.endswith("code=market_unreachable") for line in log_messages)


def test_a_stored_listing_this_epicstaff_no_longer_reads_is_an_audited_invalid_market(
    superadmin_client, weather_listed, market_server, package_store, log_messages
):
    listing = MarketListing.objects.get()
    listing.entry["versions"][0]["package"]["sha256"] = "not a digest"
    listing.save(update_fields=["entry"])

    response = _install(superadmin_client, weather_listed)

    assert response.status_code == 502
    [error] = response.json()["errors"]
    assert (error["code"], error["attr"]) == ("market_invalid", "index.plugins[weather].versions[0].package.sha256")
    assert _package_requests(market_server) == 0
    assert _nothing_stored(package_store)
    assert any(
        line.startswith("plugins.market.install_refused actor=") and line.endswith("code=market_invalid")
        for line in log_messages
    )


def test_a_redirected_package_is_not_followed_and_its_target_is_named(
    superadmin_client, weather_listed, market_server, package_store
):
    market_server.answers[WEATHER_PACKAGE] = httpx.Response(302, headers={"Location": "https://elsewhere.example/p"})

    response = _install(superadmin_client, weather_listed)

    assert response.status_code == 502
    assert response.json()["errors"][0]["code"] == "market_unreachable"
    assert "redirects to https://elsewhere.example/p" in response.json()["errors"][0]["detail"]
    assert _package_requests(market_server) == 1
    assert not any("elsewhere.example" in str(request.url) for request in market_server.requests)
    assert _nothing_stored(package_store)



def test_a_package_from_an_internal_network_source_is_downloaded_with_its_own_access(
    superadmin_client, weather_listed, market_server, settings
):
    settings.PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED = True
    certificates = CertificateAuthority("Company root CA").pem.decode()
    MarketSource.objects.filter(pk=weather_listed).update(internal_network=True, internal_ca_certificates=certificates)
    market_server.accesses.clear()

    response = _install(superadmin_client, weather_listed)

    assert response.status_code == 201, response.content
    [access] = market_server.accesses
    assert (access.internal_network, access.ca_certificates) == (True, certificates)


def test_an_internal_network_source_installs_nothing_once_the_server_stops_allowing_it(
    superadmin_client, weather_listed, market_server, settings, package_store
):
    settings.PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED = False
    MarketSource.objects.filter(pk=weather_listed).update(internal_network=True)

    response = _install(superadmin_client, weather_listed)

    assert response.status_code == 400
    assert response.json()["errors"][0]["code"] == "market_internal_network_disabled"
    assert "PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED" in response.json()["errors"][0]["detail"]
    assert _package_requests(market_server) == 0
    assert _nothing_stored(package_store)

def test_a_compressed_package_is_refused(superadmin_client, weather_listed, market, market_server, package_store):
    def body():
        yield market.read(WEATHER_PACKAGE)

    market_server.answers[WEATHER_PACKAGE] = httpx.Response(200, headers={"Content-Encoding": "gzip"}, content=body())

    response = _install(superadmin_client, weather_listed)

    assert response.json()["errors"][0]["code"] == "market_unreachable"
    assert "answered compressed (gzip)" in response.json()["errors"][0]["detail"]
    assert _nothing_stored(package_store)


@pytest.mark.parametrize(
    ("changes", "field"), [({"id": "radar"}, "manifest.id"), ({"version": "0.2.0"}, "manifest.version")]
)
def test_a_package_whose_manifest_is_another_plugin_or_version_is_a_mismatch_naming_the_field(
    superadmin_client, source_id, market, market_key, package_store, changes, field
):
    market.publish("weather", "0.1.0")
    market.replace_package(build_package(manifest=sample_manifest(**changes), signed_with=market_key))
    _sync(superadmin_client, source_id)

    response = _install(superadmin_client, source_id)

    assert response.status_code == 502
    assert response.json()["errors"][0]["code"] == "market_package_mismatch"
    assert f"its {field} is" in response.json()["errors"][0]["detail"]
    assert _nothing_stored(package_store)


# ---- the release is the stored listing's ----


def test_a_version_a_later_sync_dropped_is_a_changed_listing_and_nothing_is_downloaded(
    superadmin_client, source_id, market, market_server
):
    market.publish("weather", "0.1.0")
    market.publish("weather", "0.2.0")
    _sync(superadmin_client, source_id)

    def drop_first_version(index):
        index["plugins"][0]["versions"] = [
            entry for entry in index["plugins"][0]["versions"] if entry["version"] != "0.1.0"
        ]

    market.republish("index", drop_first_version)
    _sync(superadmin_client, source_id)

    response = _install(superadmin_client, source_id, version="0.1.0")

    assert response.status_code == 409
    assert response.json()["errors"][0]["code"] == "market_listing_changed"
    assert _package_requests(market_server) == 0


@pytest.mark.parametrize("version", ["0.3.0", "9.9.9"], ids=["a beta version", "a version never listed"])
def test_a_version_that_is_not_a_stable_one_of_the_listing_is_a_changed_listing(
    superadmin_client, source_id, market, market_server, version
):
    market.publish("weather", "0.1.0")
    market.publish("weather", "0.3.0", channel="beta")
    _sync(superadmin_client, source_id)

    response = _install(superadmin_client, source_id, version=version)

    assert response.status_code == 409
    assert response.json()["errors"][0]["code"] == "market_listing_changed"
    assert market_server.requested_names.count(package_path("weather", version)) == 0


def _unlist(index):
    index["plugins"][0]["listed"] = False


@pytest.mark.parametrize("listing", ["unlisted", "beta only", "not listed at all"])
def test_a_plugin_the_listing_does_not_offer_is_not_found(superadmin_client, source_id, market, market_server, listing):
    if listing == "beta only":
        market.publish("weather", "0.1.0", channel="beta")
    elif listing == "unlisted":
        market.publish("weather", "0.1.0")
        market.republish("index", _unlist)
    else:
        market.publish("radar", "0.1.0")
    _sync(superadmin_client, source_id)

    response = _install(superadmin_client, source_id)

    assert response.status_code == 404
    assert response.json()["errors"][0]["code"] == "market_listing_not_found"
    assert _package_requests(market_server) == 0


def test_an_unknown_source_is_not_found_and_nothing_is_fetched(superadmin_client, market_server):
    response = _install(superadmin_client, 999999)

    assert response.status_code == 404
    assert response.json()["errors"][0]["code"] == "market_source_not_found"
    assert market_server.requests == []


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [
        ("version", "latest", "invalid"),
        ("version", "1.0", "invalid"),
        ("version", "v0.1.0", "invalid"),
        ("plugin_identifier", "Weather", "invalid"),
        ("plugin_identifier", "admin", "invalid"),
        ("plugin_identifier", "../weather", "invalid"),
        ("source_id", 0, "min_value"),
        ("source_id", None, "null"),
    ],
)
def test_a_request_that_is_not_a_source_an_identifier_and_a_version_is_a_validation_error(
    superadmin_client, weather_listed, market_server, field, value, code
):
    body = {"source_id": weather_listed, "plugin_identifier": "weather", "version": "0.1.0", field: value}
    requests_before = len(market_server.requests)

    response = superadmin_client.post(INSTALL_URL, body, format="json")

    assert response.status_code == 400
    assert [(error["attr"], error["code"]) for error in response.json()["errors"]] == [(field, code)]
    assert len(market_server.requests) == requests_before
    assert not PluginPackage.objects.exists()


def test_a_source_removed_while_its_package_downloads_stores_nothing(
    superadmin_client, weather_listed, market, market_server, package_store
):
    def remove_the_source_then_answer(request):
        MarketSource.objects.filter(pk=weather_listed).delete()
        return httpx.Response(200, content=market.read(WEATHER_PACKAGE))

    market_server.answers[WEATHER_PACKAGE] = remove_the_source_then_answer

    response = _install(superadmin_client, weather_listed)

    assert response.status_code == 404
    assert response.json()["errors"][0]["code"] == "market_source_not_found"
    assert _nothing_stored(package_store)


# ---- withdrawn versions and an expired index ----


@pytest.mark.parametrize(
    ("versions", "replacement", "expected"),
    [
        (
            ["0.1.0"],
            "0.1.1",
            f"The market {MARKET_NAME} withdrew weather 0.1.0: A flaw lets it read other organizations' data. "
            "It names 0.1.1 as the version to use instead.",
        ),
        (
            "*",
            None,
            f"The market {MARKET_NAME} withdrew weather 0.1.0: A flaw lets it read other organizations' data.",
        ),
        (
            ["0.1.0+rebuilt"],
            None,
            f"The market {MARKET_NAME} withdrew weather 0.1.0: A flaw lets it read other organizations' data.",
        ),
    ],
    ids=["that version", "every version", "the same version with build metadata"],
)
def test_a_version_the_market_withdrew_is_refused_without_downloading(
    superadmin_client, weather_listed, market, market_server, package_store, log_messages, versions, replacement, expected
):
    market.republish("revocations", revoke("weather", versions, replacement_version=replacement))
    _sync(superadmin_client, weather_listed)

    response = _install(superadmin_client, weather_listed)

    assert response.status_code == 409
    [error] = response.json()["errors"]
    assert (error["code"], error["detail"]) == ("market_release_revoked", expected)
    assert _package_requests(market_server) == 0
    assert _nothing_stored(package_store)
    assert any(line.endswith("code=market_release_revoked") for line in log_messages)
    assert _store(superadmin_client)["count"] == 1


def test_a_revocation_of_another_version_or_plugin_does_not_refuse(superadmin_client, weather_listed, market):
    market.republish("revocations", revoke("weather", ["0.0.9"]))
    market.republish("revocations", revoke("radar", "*"))
    _sync(superadmin_client, weather_listed)

    assert _install(superadmin_client, weather_listed).status_code == 201


def test_a_package_whose_version_was_withdrawn_after_the_download_cannot_be_approved(
    superadmin_client, weather_listed, market
):
    review = _install(superadmin_client, weather_listed).json()
    market.republish("revocations", revoke("weather", ["0.1.0"]))
    _sync(superadmin_client, weather_listed)

    response = _approve(superadmin_client, review["id"])

    assert response.status_code == 409
    assert response.json()["errors"][0]["code"] == "market_release_revoked"
    assert PluginPackage.objects.get().review_state == ReviewState.PENDING
    assert not Plugin.objects.get().current_package_id
    assert superadmin_client.post(f"{PACKAGES_URL}{review['id']}/reject/").status_code == 204


def test_an_install_from_an_expired_index_is_refused_without_downloading(
    superadmin_client, weather_listed, market_server, package_store, log_messages
):
    MarketSource.objects.update(index_expires_at=timezone.now() - timedelta(seconds=1))

    response = _install(superadmin_client, weather_listed)

    assert response.status_code == 409
    assert response.json()["errors"][0]["code"] == "market_index_expired"
    assert "Sync the source again once the market has published a fresh index" in response.json()["errors"][0]["detail"]
    assert _package_requests(market_server) == 0
    assert _nothing_stored(package_store)
    assert any(line.endswith("code=market_index_expired") for line in log_messages)
    assert _store(superadmin_client)["count"] == 1


def test_an_index_that_has_not_expired_yet_installs(superadmin_client, weather_listed):
    MarketSource.objects.update(index_expires_at=timezone.now() + timedelta(minutes=5))

    assert _install(superadmin_client, weather_listed).status_code == 201


# ---- the identifier must be free ----


def test_a_plugin_installed_from_an_upload_takes_the_identifier(
    superadmin_client, weather_listed, market_server, running_plugin
):
    running_plugin()

    response = _install(superadmin_client, weather_listed)

    assert response.status_code == 409
    assert response.json()["errors"][0]["code"] == "plugin_identifier_taken"
    assert "it is installed from an upload" in response.json()["errors"][0]["detail"]
    assert _package_requests(market_server) == 0


def test_a_plugin_installed_from_another_source_takes_the_identifier(
    superadmin_client, weather_listed, market_server, running_plugin, other_source
):
    plugin = running_plugin()
    Plugin.objects.filter(pk=plugin.pk).update(market_source=other_source, market_source_url=other_source.base_url)

    response = _install(superadmin_client, weather_listed)

    assert response.status_code == 409
    assert "it is installed from the market source Other market" in response.json()["errors"][0]["detail"]
    assert _package_requests(market_server) == 0


def test_a_package_uploaded_by_hand_waiting_for_review_takes_the_identifier(
    superadmin_client, weather_listed, market_server, installation, superadmin
):
    data = build_package()
    installation.upload(upload_file(data), len(data), superadmin)

    response = _install(superadmin_client, weather_listed)

    assert response.status_code == 409
    assert "a package of it uploaded by hand is waiting for review" in response.json()["errors"][0]["detail"]
    assert _package_requests(market_server) == 0


def test_a_package_from_another_source_waiting_for_review_takes_the_identifier(
    superadmin_client, weather_listed, market_server, other_source
):
    assert _install(superadmin_client, weather_listed).status_code == 201
    PluginPackage.objects.update(market_source=other_source, market_source_url=other_source.base_url)

    response = _install(superadmin_client, weather_listed)

    assert response.status_code == 409
    assert "a package of it from the market source Other market is waiting for review" in response.json()["errors"][0]["detail"]
    assert _package_requests(market_server) == 1


def test_an_upload_that_lands_after_the_early_checks_is_caught_under_the_plugin_lock(
    superadmin_client, weather_listed, installation, superadmin, package_store, monkeypatch
):
    hand_made = build_package()
    save = package_store.save
    uploads_by_hand = []

    def upload_by_hand_while_the_market_file_is_stored(key, file):
        # The early checks have passed; the hand upload lands before the plugin is locked.
        if not uploads_by_hand:
            uploads_by_hand.append(key)
            installation.upload(upload_file(hand_made), len(hand_made), superadmin)
        save(key, file)

    monkeypatch.setattr(package_store, "save", upload_by_hand_while_the_market_file_is_stored)

    response = _install(superadmin_client, weather_listed)

    assert response.status_code == 409
    assert response.json()["errors"][0]["code"] == "plugin_identifier_taken"
    assert "a package of it uploaded by hand is waiting for review" in response.json()["errors"][0]["detail"]
    [pending] = PluginPackage.objects.all()
    assert (pending.market_source_url, pending.review_state) == (None, ReviewState.PENDING)
    assert list(package_store.objects) == [pending.storage_key]
    assert list(package_store.objects.values()) == [hand_made]


def test_a_package_from_the_same_source_waiting_for_review_is_replaced(superadmin_client, weather_listed):
    first = _install(superadmin_client, weather_listed).json()

    second = _install(superadmin_client, weather_listed)

    assert second.status_code == 201
    assert list(PluginPackage.objects.values_list("id", "review_state")) == [(second.json()["id"], ReviewState.PENDING)]
    assert second.json()["id"] != first["id"]


def test_an_uninstalled_plugin_keeps_its_own_refusal(superadmin_client, weather_listed, running_plugin):
    plugin = running_plugin()
    Plugin.objects.filter(pk=plugin.pk).update(state=PluginState.UNINSTALLING)

    response = _install(superadmin_client, weather_listed)

    assert response.status_code == 409
    assert response.json()["errors"][0]["code"] == "plugin_uninstalling"


# ---- approving: runs like an upload, binds the plugin ----


def test_approving_installs_the_plugin_bound_to_its_source(
    superadmin_client, weather_listed, market_key, django_capture_on_commit_callbacks
):
    review = _install(superadmin_client, weather_listed).json()

    with django_capture_on_commit_callbacks(execute=True):
        response = _approve(superadmin_client, review["id"])

    assert response.status_code == 200
    detail = response.json()
    assert detail["state"] == "running"
    assert detail["market_source"] == {"id": weather_listed, "name": MARKET_NAME, "url": MARKET_URL}
    assert detail["current_package"]["market_source"] == detail["market_source"]
    plugin = Plugin.objects.select_related("current_package").get(identifier="weather")
    assert (plugin.market_source_id, plugin.market_source_url) == (weather_listed, MARKET_URL)
    assert plugin.current_package.signer_public_key == market_key.public_key.to_text()
    assert superadmin_client.get(f"{PLUGINS_URL}").json()[0]["market_source"]["id"] == weather_listed


def test_a_backend_from_a_market_runs_on_the_node_with_the_market_key(
    superadmin_client, source_id, market, market_key, plugin_node, node_client, django_capture_on_commit_callbacks
):
    market.publish(manifest=backend_manifest())
    _sync(superadmin_client, source_id)
    review = _install(superadmin_client, source_id, version="0.2.0").json()

    with django_capture_on_commit_callbacks(execute=True):
        detail = _approve(superadmin_client, review["id"]).json()

    assert detail["state"] == "provisioning"
    [placement] = node_client.get(DESIRED_STATE_URL).json()["placements"]
    assert placement["package"]["trust"] == "trusted"
    assert placement["package"]["signer_public_key"] == market_key.public_key.to_text()


def test_a_package_whose_source_was_removed_cannot_be_approved_and_can_be_rejected(superadmin_client, weather_listed):
    review = _install(superadmin_client, weather_listed).json()
    assert superadmin_client.delete(f"{SOURCES_URL}{weather_listed}/").status_code == 204

    response = _approve(superadmin_client, review["id"])

    assert response.status_code == 409
    assert response.json()["errors"][0]["code"] == "market_source_removed"
    assert PluginPackage.objects.get().review_state == ReviewState.PENDING
    again = superadmin_client.get(f"{PACKAGES_URL}{review['id']}/review/").json()
    assert again["market_source"] == {"id": None, "name": None, "url": MARKET_URL}
    assert superadmin_client.post(f"{PACKAGES_URL}{review['id']}/reject/").status_code == 204
    assert not Plugin.objects.exists()


def test_a_package_whose_key_the_source_no_longer_pins_cannot_be_approved(superadmin_client, weather_listed):
    review = _install(superadmin_client, weather_listed).json()
    replacement = generate_secret_key().public_key
    MarketSourceKey.objects.update(public_key=replacement.to_text(), key_id=replacement.display_id)

    response = _approve(superadmin_client, review["id"])

    assert response.status_code == 502
    assert response.json()["errors"][0]["code"] == "market_package_untrusted"
    package = PluginPackage.objects.get()
    assert (package.review_state, package.trust, package.signer_public_key) == (ReviewState.PENDING, "untrusted", None)
    assert not Plugin.objects.get().current_package_id


def test_a_package_from_a_renamed_source_is_still_approved(
    superadmin_client, weather_listed, django_capture_on_commit_callbacks
):
    review = _install(superadmin_client, weather_listed).json()
    MarketSource.objects.update(name="Renamed market")

    with django_capture_on_commit_callbacks(execute=True):
        response = _approve(superadmin_client, review["id"])

    assert response.status_code == 200
    assert Plugin.objects.get().current_package.signer_key_name == "Renamed market"


# ---- a bound plugin is not changed by upload ----


@pytest.mark.parametrize(
    ("source_removed", "expected"),
    [
        (
            False,
            f"Weather was installed from the market source {MARKET_NAME}, so it cannot be changed by uploading a "
            "package. Update it from its market source on the plugin's page.",
        ),
        (
            True,
            f"Weather was installed from the removed market source {MARKET_URL}, so it cannot be changed by "
            "uploading a package. Its source was removed, so it cannot be updated. To install another version, "
            "delete the plugin permanently (Delete permanently, which also deletes its data), then install it again.",
        ),
    ],
    ids=["source kept", "source removed"],
)
def test_uploading_a_package_of_a_plugin_installed_from_a_market_is_refused(
    superadmin_client, weather_listed, django_capture_on_commit_callbacks, source_removed, expected
):
    review = _install(superadmin_client, weather_listed).json()
    with django_capture_on_commit_callbacks(execute=True):
        assert _approve(superadmin_client, review["id"]).status_code == 200
    if source_removed:
        assert superadmin_client.delete(f"{SOURCES_URL}{weather_listed}/").status_code == 204

    response = superadmin_client.post(
        PACKAGES_URL, {"file": upload_file(build_package(manifest=sample_manifest(version="0.2.0")))}, format="multipart"
    )

    assert response.status_code == 409
    [error] = response.json()["errors"]
    assert (error["code"], error["detail"]) == ("plugin_bound_to_market", expected)
    assert list(PluginPackage.objects.values_list("version", flat=True)) == ["0.1.0"]


# ---- the gate ----


def test_an_org_admin_is_refused(client_as, admin_acme, acme, weather_listed, market_server):
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

    response = _install(client, weather_listed)

    assert response.status_code == 403
    assert response.json()["errors"][0]["code"] == "permission_denied"
    assert _package_requests(market_server) == 0
    assert not PluginPackage.objects.exists()


@pytest.mark.parametrize("key_type", ["superadmin user key", "system key"])
def test_api_keys_are_refused_even_a_superadmin_s(issue_api_key, superadmin_user, weather_listed, market_server, key_type):
    raw_key, _ = issue_api_key(user=superadmin_user) if key_type == "superadmin user key" else issue_api_key()
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=raw_key)

    response = _install(client, weather_listed)

    assert response.status_code == 403
    assert response.json()["errors"][0]["code"] == "permission_denied"
    assert _package_requests(market_server) == 0


def test_a_plugin_service_account_key_gets_nothing(weather_client, source_id, market, market_server):
    market.publish("radar", "1.0.0")
    MarketSyncService().sync(MarketSource.objects.get(pk=source_id), actor=None)

    response = _install(weather_client, source_id, "radar", "1.0.0")

    # The admin views read no plugin credential, so the key counts for nothing: anonymous.
    assert response.status_code == 401
    assert response.json()["errors"][0]["code"] == "not_authenticated"
    assert market_server.requested_names.count(package_path("radar", "1.0.0")) == 0
    assert not PluginPackage.objects.filter(plugin__identifier="radar").exists()


def test_anonymous_callers_must_log_in(anonymous_client):
    response = _install(anonymous_client, 1)

    assert response.status_code == 401
    assert response.json()["errors"][0]["code"] == "not_authenticated"
