"""The listings' images: downloaded at sync, checked against the signed index, stored once by
hash, cleaned up when no listing names them, and served from EpicStaff's own origin."""

import hashlib
from datetime import timedelta

import httpx
import pytest
from django.utils import timezone
from plugins.market import market_media_service, market_sync_service
from plugins.market.market_media_service import MarketMediaService, media_storage_key
from plugins.market.market_sync_service import MarketSyncService
from plugins.models import MarketListing, MarketMedia, MarketMediaRefusal, MarketSource
from rest_framework.test import APIClient

from tests.plugins_tests.market_helpers import (  # noqa: F401
    run_sync,
    INERT_SVG,
    MarketFolder,
    MarketServer,
    jpeg_image,
    market,
    market_key,
    market_server,
    media_store,
    png_image,
    serve_markets,
    webp_image,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("plugins_enabled")]

SOURCES_URL = "/api/admin/plugin-market-sources/"
OTHER_MARKET_URL = "https://other-market.example/"
ICON = png_image("weather icon")
SCREENSHOT = jpeg_image("weather screenshot")


def _media_url(sha256):
    return f"/api/plugin-store/media/{sha256}/"


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _add_source(client, url, key):
    response = client.post(SOURCES_URL, {"url": url, "public_key": key.public_key.to_text()}, format="json")
    assert response.status_code == 201, response.content
    return response.json()["id"]


def _sync(client, source_id):
    run_sync(source_id)
    response = client.get(f"{SOURCES_URL}{source_id}/")
    assert response.status_code == 200
    assert response.json()["sync"]["status"] == "ok", response.json()["sync"]


@pytest.fixture
def source_id(superadmin_client, market_server, market_key):
    return _add_source(superadmin_client, market_server.base_url, market_key)


@pytest.fixture
def weather_with_images(superadmin_client, market, source_id):
    """Weather listed with an icon and one screenshot, not synced yet; the source's id."""
    market.publish("weather", "0.1.0")
    market.set_listing("weather", icon=ICON, screenshots=[(SCREENSHOT, "The forecast")])
    return source_id


def _stored():
    """The hashes of the images stored, for every source."""
    return set(MarketMedia.objects.values_list("sha256", flat=True))


def _refused(source_id=None):
    """The hashes refused, by one source or by any."""
    refusals = MarketMediaRefusal.objects.all()
    if source_id is not None:
        refusals = refusals.filter(source_id=source_id)
    return set(refusals.values_list("sha256", flat=True))


def _image_requests(server):
    return [name for name in server.requested_names if "/media/" in name]


def _republish_reference(market, kind, data, plugin_id="weather", path=None):
    """List `data` (served at `path`, else the reference's own path) as the plugin's icon or first
    screenshot, the index naming its real SHA-256 and size: bytes that break no hash rule, only
    the format ones."""

    def change(index):
        plugin = next(plugin for plugin in index["plugins"] if plugin["id"] == plugin_id)
        reference = plugin["icon"] if kind == "icon" else plugin["screenshots"][0]
        if path is not None:
            reference["path"] = path
        reference["sha256"] = _sha256(data)
        reference["size"] = len(data)
        market.write(reference["path"], data)

    market.republish("index", change)


# ---- downloading at sync ----


def test_a_sync_stores_each_image_checked_with_its_media_type(
    superadmin_client, weather_with_images, market_server, media_store
):
    _sync(superadmin_client, weather_with_images)

    assert set(MarketMedia.objects.values_list("sha256", "media_type", "size")) == {
        (_sha256(ICON), "image/png", len(ICON)),
        (_sha256(SCREENSHOT), "image/jpeg", len(SCREENSHOT)),
    }
    assert media_store.objects == {
        media_storage_key(_sha256(ICON)): ICON,
        media_storage_key(_sha256(SCREENSHOT)): SCREENSHOT,
    }


def test_an_image_two_sources_name_is_downloaded_and_stored_once(
    superadmin_client, market, market_server, market_key, media_store, tmp_path_factory, monkeypatch
):
    other_key = market_key
    other = MarketFolder(tmp_path_factory.mktemp("other-market") / "market", other_key, name="Other market")
    other_server = MarketServer(other, base_url=OTHER_MARKET_URL)
    serve_markets(monkeypatch, market_server, other_server)
    for folder in (market, other):
        folder.publish("weather", "0.1.0")
        folder.set_listing("weather", icon=ICON)
    first = _add_source(superadmin_client, market_server.base_url, market_key)
    second = _add_source(superadmin_client, OTHER_MARKET_URL, other_key)

    _sync(superadmin_client, first)
    _sync(superadmin_client, second)

    assert _stored() == {_sha256(ICON)}
    assert list(media_store.objects) == [media_storage_key(_sha256(ICON))]
    assert len(_image_requests(market_server)) == 1
    assert _image_requests(other_server) == []
    assert set(MarketListing.objects.values_list("icon_sha256", flat=True)) == {_sha256(ICON)}


def test_the_next_sync_asks_for_no_image_already_stored(
    superadmin_client, weather_with_images, market, market_server, media_store
):
    _sync(superadmin_client, weather_with_images)
    market.publish("weather", "0.2.0")
    market_server.requests.clear()

    _sync(superadmin_client, weather_with_images)

    assert _image_requests(market_server) == []
    assert "index.json" in market_server.requested_names


def test_a_failed_sync_downloads_no_image(superadmin_client, weather_with_images, market, market_server, media_store):
    path = market.image_reference("weather", "icon")["path"]
    market_server.answers[path] = httpx.Response(500)
    _sync(superadmin_client, weather_with_images)
    MarketMediaRefusal.objects.update(attempted_at=timezone.now() - timedelta(days=2))
    market_server.answers.pop(path)
    market.publish("weather", "0.2.0")
    market.write("index.json", market.read("index.json").replace(b'"weather"', b'"weathex"', 1))
    market_server.requests.clear()

    run_sync(weather_with_images)

    assert MarketSource.objects.get(pk=weather_with_images).sync_status == "failing"
    assert _image_requests(market_server) == []
    assert _sha256(ICON) in _refused() and _sha256(ICON) not in _stored()


def test_images_of_a_plugin_the_store_does_not_show_are_not_downloaded(
    superadmin_client, weather_with_images, market, market_server, media_store
):
    market.republish("index", lambda index: index["plugins"][0].update(listed=False))

    _sync(superadmin_client, weather_with_images)

    assert _image_requests(market_server) == []
    assert _stored() == set()


@pytest.mark.parametrize(
    "served",
    [
        pytest.param(ICON + b"x", id="one byte more"),
        pytest.param(ICON[:-1], id="one byte less"),
        pytest.param(png_image("another icon", size=len(ICON)), id="another sha256 of the same size"),
    ],
)
def test_an_image_that_is_not_the_one_the_index_lists_is_refused_and_the_sync_still_succeeds(
    superadmin_client, weather_with_images, market, market_server, media_store, log_messages, served
):
    market.write(market.image_reference("weather", "icon")["path"], served)

    _sync(superadmin_client, weather_with_images)

    assert _stored() == {_sha256(SCREENSHOT)}
    assert _refused(weather_with_images) == {_sha256(ICON)}
    assert media_storage_key(_sha256(ICON)) not in media_store.objects
    source = MarketSource.objects.get(pk=weather_with_images)
    assert source.sync_status == "ok"
    assert any(
        f"Market source {source.pk}: icon {_sha256(ICON)} refused" in message for message in log_messages
    )


@pytest.mark.parametrize(
    ("kind", "data", "path", "reason"),
    [
        pytest.param("icon", b"<html><body>hi</body></html>", None, "is not a PNG image", id="html named png"),
        pytest.param("screenshot", png_image("not a jpeg"), None, "is not a JPEG image", id="png named jpg"),
        pytest.param(
            "icon",
            b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
            "packages/weather/media/scripted.svg",
            "script",
            id="svg with a script",
        ),
        pytest.param(
            "icon",
            b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><rect/></svg>',
            "packages/weather/media/handler.svg",
            "onload",
            id="svg with an event handler",
        ),
        pytest.param(
            "icon",
            b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">'
            b'<image xlink:href="https://tracker.example/pixel.png"/></svg>',
            "packages/weather/media/outside.svg",
            "href",
            id="svg with an outside reference",
        ),
    ],
)
def test_an_image_breaking_a_format_rule_is_refused_logged_and_never_served(
    superadmin_client, weather_with_images, market, market_server, media_store, log_messages, kind, data, path, reason
):
    _republish_reference(market, kind, data, path=path)

    _sync(superadmin_client, weather_with_images)

    sha256 = _sha256(data)
    assert sha256 in _refused(weather_with_images) and sha256 not in _stored()
    assert media_storage_key(sha256) not in media_store.objects
    assert MarketSource.objects.get(pk=weather_with_images).sync_status == "ok"
    [warning] = [message for message in log_messages if sha256 in message]
    assert reason in warning
    assert APIClient().get(_media_url(sha256)).status_code == 404


def test_a_redirected_image_is_not_followed_and_is_refused(
    superadmin_client, weather_with_images, market, market_server, media_store
):
    path = market.image_reference("weather", "icon")["path"]
    market_server.answers[path] = httpx.Response(302, headers={"location": "http://10.0.0.1/icon.png"})

    _sync(superadmin_client, weather_with_images)

    assert _sha256(ICON) in _refused() and _sha256(ICON) not in _stored()
    assert not any(str(request.url).startswith("http://10.0.0.1") for request in market_server.requests)


def test_a_refused_image_is_asked_for_again_only_a_day_later(
    superadmin_client, weather_with_images, market, market_server, media_store
):
    path = market.image_reference("weather", "icon")["path"]
    market_server.answers[path] = httpx.Response(404)
    _sync(superadmin_client, weather_with_images)
    market_server.answers.pop(path)
    market_server.requests.clear()

    _sync(superadmin_client, weather_with_images)
    assert path not in market_server.requested_names
    MarketMediaRefusal.objects.filter(sha256=_sha256(ICON)).update(
        attempted_at=timezone.now() - timedelta(days=1, minutes=1)
    )
    _sync(superadmin_client, weather_with_images)

    assert market_server.requested_names.count(path) == 1
    assert _sha256(ICON) in _stored()


def test_one_source_s_refusal_never_holds_back_another_source_s_image(
    superadmin_client, market, market_server, market_key, media_store, tmp_path_factory, monkeypatch
):
    hostile = MarketFolder(tmp_path_factory.mktemp("hostile-market") / "market", market_key, name="Hostile market")
    hostile_server = MarketServer(hostile, base_url=OTHER_MARKET_URL)
    serve_markets(monkeypatch, market_server, hostile_server)
    for folder in (market, hostile):
        folder.publish("weather", "0.1.0")
        folder.set_listing("weather", icon=ICON)
    # The hostile market names the owner's hash and serves other bytes for it.
    hostile_server.answers[hostile.image_reference("weather", "icon")["path"]] = httpx.Response(
        200, content=png_image("not the icon", size=len(ICON))
    )
    owner = _add_source(superadmin_client, market_server.base_url, market_key)
    hostile_id = _add_source(superadmin_client, OTHER_MARKET_URL, market_key)

    _sync(superadmin_client, hostile_id)
    _sync(superadmin_client, owner)

    assert _refused(hostile_id) == {_sha256(ICON)}
    assert _refused(owner) == set()
    assert _stored() == {_sha256(ICON)}
    assert media_store.objects[media_storage_key(_sha256(ICON))] == ICON


def test_a_source_s_own_refusal_still_waits_a_day_while_another_source_stores_the_image(
    superadmin_client, market, market_server, market_key, media_store, tmp_path_factory, monkeypatch
):
    other = MarketFolder(tmp_path_factory.mktemp("other-market") / "market", market_key, name="Other market")
    other_server = MarketServer(other, base_url=OTHER_MARKET_URL)
    serve_markets(monkeypatch, market_server, other_server)
    for folder in (market, other):
        folder.publish("weather", "0.1.0")
        folder.set_listing("weather", icon=ICON)
    path = market.image_reference("weather", "icon")["path"]
    market_server.answers[path] = httpx.Response(500)
    first = _add_source(superadmin_client, market_server.base_url, market_key)
    second = _add_source(superadmin_client, OTHER_MARKET_URL, market_key)
    _sync(superadmin_client, first)
    market_server.answers.pop(path)
    market_server.requests.clear()

    _sync(superadmin_client, first)

    assert path not in market_server.requested_names
    assert _refused(first) == {_sha256(ICON)} and _stored() == set()
    _sync(superadmin_client, second)
    assert _stored() == {_sha256(ICON)}


def test_a_refusal_of_a_hash_the_source_no_longer_names_is_deleted(
    superadmin_client, weather_with_images, market, market_server, media_store
):
    market_server.answers[market.image_reference("weather", "icon")["path"]] = httpx.Response(404)
    _sync(superadmin_client, weather_with_images)
    assert _refused(weather_with_images) == {_sha256(ICON)}

    market.set_listing("weather", clear=frozenset({"icon"}))
    _sync(superadmin_client, weather_with_images)

    assert _refused() == set()


def test_removing_a_source_deletes_its_refusals(superadmin_client, weather_with_images, market, market_server, media_store):
    market_server.answers[market.image_reference("weather", "icon")["path"]] = httpx.Response(404)
    _sync(superadmin_client, weather_with_images)

    assert superadmin_client.delete(f"{SOURCES_URL}{weather_with_images}/").status_code == 204

    assert _refused() == set()


def test_a_bucket_failure_while_storing_images_does_not_fail_the_sync(
    superadmin_client, weather_with_images, market_server, monkeypatch
):
    class FailingBucket:
        def save(self, key, file):
            raise ConnectionError("the bucket is down")

    monkeypatch.setattr(market_media_service, "get_package_store", lambda: FailingBucket())

    _sync(superadmin_client, weather_with_images)

    assert MarketListing.objects.filter(source_id=weather_with_images).count() == 1
    assert _stored() == set()


# ---- the limits of one run ----


class SteppingClock:
    """A clock that moves `step` seconds forward on every image request the market answers."""

    def __init__(self, server, step):
        self.now = 0.0
        self.server = server
        self.step = step

    def __call__(self):
        return self.now

    def answer(self, request):
        self.now += self.step
        name = str(request.url).removeprefix(self.server.base_url)
        return httpx.Response(200, content=(self.server.folder.directory / name).read_bytes())


def _three_icons(market):
    for plugin_id in ("alpha", "bravo", "charlie"):
        market.publish(plugin_id, "1.0.0")
        market.set_listing(plugin_id, icon=png_image(plugin_id))


def _sync_listings_only(source_id):
    """A sync whose image run has no time, so the next run starts with every image missing."""
    media = MarketMediaService(clock=_FrozenAfterStart())
    MarketSyncService(media=media).sync(MarketSource.objects.get(pk=source_id), actor=None)


class _FrozenAfterStart:
    """A clock past any image run's time from its second reading on: the images get no time."""

    def __init__(self):
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return 0.0 if self.calls == 1 else 1000.0


def test_a_run_stops_when_its_time_is_up_and_the_next_continues(market, market_server, source_id, media_store):
    _three_icons(market)
    _sync_listings_only(source_id)
    assert _stored() == set()
    clock = SteppingClock(market_server, step=6)
    for plugin_id in ("alpha", "bravo", "charlie"):
        market_server.answers[market.image_reference(plugin_id)["path"]] = clock.answer
    source = MarketSource.objects.get(pk=source_id)

    first = MarketMediaService(clock=clock).fetch_missing(source, seconds=10)
    second = MarketMediaService(clock=clock).fetch_missing(source, seconds=10)

    assert (first.stored, first.left) == (2, 1)
    assert (second.stored, second.left) == (1, 0)
    assert len(_stored()) == 3


@pytest.mark.parametrize(
    ("limit", "value"),
    [
        ("MAX_MEDIA_FILES_PER_RUN", 2),
        ("MAX_MEDIA_BYTES_PER_RUN", 2 * len(png_image("alpha"))),
    ],
)
def test_a_run_stops_at_its_file_and_byte_limits_and_the_next_continues(
    market, market_server, source_id, media_store, monkeypatch, limit, value
):
    _three_icons(market)
    _sync_listings_only(source_id)
    monkeypatch.setattr(market_media_service, limit, value)
    source = MarketSource.objects.get(pk=source_id)

    first = MarketMediaService().fetch_missing(source, seconds=10)
    second = MarketMediaService().fetch_missing(source, seconds=10)

    assert (first.stored, first.left) == (2, 1)
    assert (second.stored, second.left) == (1, 0)


def test_a_source_stops_at_its_storage_limit_until_its_images_shrink(
    market, market_server, source_id, media_store, monkeypatch
):
    _three_icons(market)
    _sync_listings_only(source_id)
    monkeypatch.setattr(market_media_service, "MAX_MEDIA_BYTES_PER_SOURCE", 2 * len(png_image("alpha")))
    source = MarketSource.objects.get(pk=source_id)

    MarketMediaService().fetch_missing(source, seconds=10)
    stuck = MarketMediaService().fetch_missing(source, seconds=10)

    assert len(_stored()) == 2
    assert (stuck.stored, stuck.left) == (0, 1)


def test_a_sync_gives_its_image_run_two_minutes(market, market_server, source_id, media_store, monkeypatch):
    market.publish("weather", "0.1.0")
    market.set_listing("weather", icon=png_image("weather"))
    given = []
    original = MarketMediaService.fetch_missing

    def recording(self, source, seconds):
        given.append(seconds)
        return original(self, source, seconds)

    monkeypatch.setattr(MarketMediaService, "fetch_missing", recording)

    run_sync(source_id)

    assert given == [120.0]
    assert _stored() == {_sha256(png_image("weather"))}


def test_the_per_run_limits_are_500_files_and_128_mebibytes():
    assert (market_media_service.MAX_MEDIA_FILES_PER_RUN, market_media_service.MAX_MEDIA_BYTES_PER_RUN) == (
        500,
        128 * 1024 * 1024,
    )
    assert market_media_service.MAX_MEDIA_BYTES_PER_SOURCE == 256 * 1024 * 1024
    assert not hasattr(market_sync_service, "SYNC_CEILING_SECONDS")
    assert not hasattr(market_sync_service, "MAX_MEDIA_SECONDS_PER_SYNC")


def test_icons_are_downloaded_before_screenshots(market, market_server, source_id, media_store, monkeypatch):
    market.publish("alpha", "1.0.0")
    market.set_listing("alpha", screenshots=[webp_image("alpha screenshot")])
    market.publish("bravo", "1.0.0")
    market.set_listing("bravo", icon=png_image("bravo"))
    _sync_listings_only(source_id)
    monkeypatch.setattr(market_media_service, "MAX_MEDIA_FILES_PER_RUN", 1)

    MarketMediaService().fetch_missing(MarketSource.objects.get(pk=source_id), seconds=10)

    assert _stored() == {_sha256(png_image("bravo"))}


# ---- cleaning up ----


def test_an_image_the_listing_no_longer_names_is_deleted_after_the_next_sync(
    superadmin_client, weather_with_images, market, market_server, media_store
):
    _sync(superadmin_client, weather_with_images)

    market.set_listing("weather", clear=frozenset({"screenshots"}))
    _sync(superadmin_client, weather_with_images)

    assert _stored() == {_sha256(ICON)}
    assert list(media_store.objects) == [media_storage_key(_sha256(ICON))]


def test_removing_a_source_deletes_the_images_only_it_named(
    superadmin_client, market, market_server, market_key, media_store, tmp_path_factory, monkeypatch
):
    other = MarketFolder(tmp_path_factory.mktemp("other-market") / "market", market_key, name="Other market")
    other_server = MarketServer(other, base_url=OTHER_MARKET_URL)
    serve_markets(monkeypatch, market_server, other_server)
    market.publish("weather", "0.1.0")
    market.set_listing("weather", icon=ICON, screenshots=[SCREENSHOT])
    other.publish("weather", "0.1.0")
    other.set_listing("weather", icon=ICON)
    first = _add_source(superadmin_client, market_server.base_url, market_key)
    second = _add_source(superadmin_client, OTHER_MARKET_URL, market_key)
    _sync(superadmin_client, first)
    _sync(superadmin_client, second)

    assert superadmin_client.delete(f"{SOURCES_URL}{first}/").status_code == 204

    assert _stored() == {_sha256(ICON)}
    assert list(media_store.objects) == [media_storage_key(_sha256(ICON))]


def test_a_file_the_bucket_fails_to_delete_keeps_its_row_and_the_next_cleanup_deletes_it(
    superadmin_client, weather_with_images, market, market_server, media_store, monkeypatch, log_messages
):
    _sync(superadmin_client, weather_with_images)
    market.set_listing("weather", clear=frozenset({"icon", "screenshots"}))
    stuck = media_storage_key(_sha256(ICON))
    delete = media_store.delete

    def delete_failing_once_for_the_icon(key):
        if key == stuck:
            monkeypatch.setattr(media_store, "delete", delete)
            raise ConnectionError("the bucket hung up")
        delete(key)

    monkeypatch.setattr(media_store, "delete", delete_failing_once_for_the_icon)

    _sync(superadmin_client, weather_with_images)
    assert _stored() == {_sha256(ICON)}
    assert list(media_store.objects) == [stuck]
    assert any(f"Could not delete market image {_sha256(ICON)}" in message for message in log_messages)

    _sync(superadmin_client, weather_with_images)

    assert _stored() == set()
    assert media_store.objects == {}


def test_cleanup_runs_when_downloading_fails(superadmin_client, weather_with_images, market, market_server, media_store):
    _sync(superadmin_client, weather_with_images)
    market.set_listing("weather", icon=png_image("a new icon"), clear=frozenset({"screenshots"}))

    def bucket_down(key, file):
        raise ConnectionError("the bucket is down")

    media_store.save = bucket_down

    _sync(superadmin_client, weather_with_images)

    assert _stored() == set()
    assert media_store.objects == {}


def test_a_programming_error_while_refreshing_images_is_not_swallowed(
    superadmin_client, weather_with_images, market_server, media_store, monkeypatch
):
    def broken(self, source, seconds):
        raise TypeError("a bug")

    monkeypatch.setattr(MarketMediaService, "fetch_missing", broken)

    run_sync(weather_with_images)

    # Not one of the failures an image may have: the job records it as an unexpected error.
    source = MarketSource.objects.get(pk=weather_with_images)
    assert (source.sync_status, source.sync_error_code) == ("failing", "market_sync_error")
    assert source.sync_error_message.startswith("An unexpected error stopped this sync (reference ")


def test_image_references_the_index_reader_dropped_are_logged_once_per_sync(
    superadmin_client, market, market_server, source_id, media_store, log_messages
):
    market.publish("weather", "0.1.0")

    def name_unusable_images(index):
        index["plugins"][0]["icon"] = {"path": "packages/weather/media/icon.gif", "sha256": "a" * 64, "size": 10}
        index["plugins"][0]["screenshots"] = [
            {"path": "packages/weather/media/shot.svg", "sha256": "b" * 64, "size": 10}
        ]

    market.republish_unreadable_index(name_unusable_images)

    _sync(superadmin_client, source_id)

    assert MarketListing.objects.get().icon_sha256 is None
    [warning] = [message for message in log_messages if "image references left out" in message]
    assert warning.startswith(f"Market source {source_id} (Example market): 2 image references left out")


def test_a_refused_image_no_listing_names_is_forgotten(
    superadmin_client, weather_with_images, market, market_server, media_store
):
    market_server.answers[market.image_reference("weather", "icon")["path"]] = httpx.Response(404)
    _sync(superadmin_client, weather_with_images)
    assert _sha256(ICON) in _refused() and _sha256(ICON) not in _stored()

    market.set_listing("weather", clear=frozenset({"icon"}))
    _sync(superadmin_client, weather_with_images)

    assert _sha256(ICON) not in _refused()


# ---- serving ----


@pytest.mark.parametrize(
    ("data", "media_type"),
    [(ICON, "image/png"), (INERT_SVG, "image/svg+xml")],
    ids=["png", "svg"],
)
def test_a_stored_image_is_served_without_login_with_its_checked_type_and_safe_headers(
    superadmin_client, market, market_server, source_id, media_store, data, media_type
):
    market.publish("weather", "0.1.0")
    market.set_listing("weather", icon=data)
    _sync(superadmin_client, source_id)

    response = APIClient().get(_media_url(_sha256(data)))

    assert response.status_code == 200
    assert response.content == data
    assert response["Content-Type"] == media_type
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["Content-Security-Policy"] == "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    assert response["Cross-Origin-Resource-Policy"] == "same-origin"
    assert response["Cache-Control"] == "public, max-age=31536000, immutable"


def test_the_content_type_comes_from_the_stored_row_never_from_the_bytes(media_store):
    html = b"<html><script>alert(1)</script></html>"
    MarketMedia.objects.create(
        sha256=_sha256(html), media_type="image/png", size=len(html), stored_at=timezone.now()
    )
    media_store.objects[media_storage_key(_sha256(html))] = html

    response = APIClient().get(_media_url(_sha256(html)))

    assert response["Content-Type"] == "image/png"
    assert response["X-Content-Type-Options"] == "nosniff"


@pytest.mark.parametrize(
    "sha256",
    [
        pytest.param(_sha256(b"never stored"), id="unknown"),
        pytest.param("not-a-hash", id="not a hash"),
        pytest.param(_sha256(b"never stored").upper(), id="upper case"),
    ],
)
def test_an_unknown_image_is_not_found(media_store, sha256):
    response = APIClient().get(_media_url(sha256))

    assert response.status_code == 404
    assert response.json()["errors"][0]["code"] == "not_found"


def test_a_refused_image_is_not_found(superadmin_client, weather_with_images, market, market_server, media_store):
    path = market.image_reference("weather", "icon")["path"]
    market_server.answers[path] = httpx.Response(200, content=b"<html>not the icon</html>")
    _sync(superadmin_client, weather_with_images)

    assert APIClient().get(_media_url(_sha256(ICON))).status_code == 404


def test_a_stored_image_whose_file_is_gone_is_not_found_and_downloaded_again_by_the_next_sync(
    superadmin_client, weather_with_images, market, market_server, media_store
):
    _sync(superadmin_client, weather_with_images)
    media_store.objects.pop(media_storage_key(_sha256(ICON)))

    assert APIClient().get(_media_url(_sha256(ICON))).status_code == 404
    _sync(superadmin_client, weather_with_images)

    assert media_store.objects[media_storage_key(_sha256(ICON))] == ICON
    assert APIClient().get(_media_url(_sha256(ICON))).status_code == 200

