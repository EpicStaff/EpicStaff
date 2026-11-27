"""A really signed market folder, built with the SDK's `market_folder`, served by `httpx.MockTransport`.

The folder is what `epicstaff-plugin market init` and `market add` write, so a sync that accepts
it accepts what a market operator publishes. Only `sign_index_by_hand` (and
`republish_unreadable_index`, which uses it) signs by hand: the SDK refuses to sign an index this
EpicStaff cannot read, as a market's own tools must.
"""

import hashlib
import json
import smtplib
from collections.abc import Callable
from pathlib import Path

from unittest.mock import patch

import fakeredis
import httpx
import pytest
from django.core.mail.backends.base import BaseEmailBackend
from django.utils import timezone
from epicstaff_plugin import market_folder
from epicstaff_plugin.contracts.market import MARKET_FILES, MarketFileKind
from epicstaff_plugin.market_folder import ListingDetails, ListingOptions, MarketMetadata, Screenshot
from epicstaff_plugin.market_signing import index_trusted_comment, sign_market_file
from epicstaff_plugin.signing import SecretKey, generate_secret_key, sign
from plugins.market.market_sync_job import MarketSyncJob
from plugins.models import MarketSource
from tables.services.redis_service import RedisService

from tests.plugins_tests.conftest import InMemoryPackageStore
from tests.plugins_tests.package_builder import build_package, sample_manifest

MARKET_HOST = "market.example"
MARKET_URL = f"https://{MARKET_HOST}/epicstaff/"
MARKET_NAME = "Example market"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
INERT_SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 8 8"><rect width="8" height="8"/></svg>'


def png_image(seed: str, size: int = 64) -> bytes:
    """A PNG by its first bytes (images are never decoded), distinct for each `seed`, `size` bytes."""
    body = (seed.encode("utf-8") * size)[: size - len(PNG_SIGNATURE)]
    return PNG_SIGNATURE + body.ljust(size - len(PNG_SIGNATURE), b"\x00")


def jpeg_image(seed: str) -> bytes:
    return b"\xff\xd8\xff\xe0" + seed.encode("utf-8") * 8


def webp_image(seed: str) -> bytes:
    body = b"VP8 " + seed.encode("utf-8") * 8
    return b"RIFF" + (len(body) + 4).to_bytes(4, "little") + b"WEBP" + body


class MarketFolder:
    """A market folder on disk, signed with `secret_key`."""

    def __init__(self, directory: Path, secret_key: SecretKey, name: str = MARKET_NAME):
        self.directory = directory
        self.secret_key = secret_key
        market_folder.initialise(
            directory,
            secret_key,
            MarketMetadata(
                name=name,
                description="Plugins reviewed by Example.",
                homepage="https://example.com/",
                contact="market@example.com",
            ),
        )

    def publish(
        self, plugin_id: str = "weather", version: str = "0.1.0", manifest: dict | None = None, **options
    ) -> None:
        """Add a package of `plugin_id` at `version` the way `market add` does; of `manifest`
        when given (its id and version win)."""
        manifest = manifest or sample_manifest(id=plugin_id, version=version, name=plugin_id.capitalize())
        package_path = self.directory.parent / f"{manifest['id']}-{manifest['version']}.esplugin"
        package_path.write_bytes(build_package(manifest=manifest))
        market_folder.add_package(self.directory, package_path, self.secret_key, ListingOptions(**options))

    def set_listing(self, plugin_id: str = "weather", **details) -> None:
        """Set what the store shows about a listed plugin, as `market listing` does: `details` are
        `ListingDetails` fields, `icon` the bytes of an image file and `screenshots` a list of
        bytes or of `(bytes, caption)` pairs."""
        if "icon" in details:
            details["icon"] = self.image_file(details["icon"], f"{plugin_id}-icon")
        if "screenshots" in details:
            details["screenshots"] = tuple(
                Screenshot(self.image_file(data, f"{plugin_id}-screenshot-{position}"), caption)
                for position, (data, caption) in enumerate(
                    shot if isinstance(shot, tuple) else (shot, None) for shot in details["screenshots"]
                )
            )
        market_folder.set_listing(self.directory, plugin_id, self.secret_key, ListingDetails(**details))

    def image_file(self, data: bytes, stem: str) -> Path:
        """`data` written outside the market folder, named by its format, for `set_listing`."""
        extension = (
            ".svg" if data.lstrip().startswith(b"<") else ".jpg" if data.startswith(b"\xff\xd8") else ".webp"
            if data.startswith(b"RIFF") else ".png"
        )
        images = self.directory.parent / "images"
        images.mkdir(exist_ok=True)
        path = images / f"{stem}{extension}"
        path.write_bytes(data)
        return path

    def image_reference(self, plugin_id: str = "weather", kind: str = "icon", position: int = 0) -> dict:
        """The index's reference to the plugin's icon, or to its screenshot at `position`."""
        plugin = next(plugin for plugin in json.loads(self.read("index.json"))["plugins"] if plugin["id"] == plugin_id)
        return plugin["icon"] if kind == "icon" else plugin["screenshots"][position]

    def replace_package(self, data: bytes, plugin_id: str = "weather", version: str = "0.1.0") -> None:
        """Serve `data` as the package of `plugin_id` at `version`, the index listing its SHA-256
        and size, as a market that published those bytes would."""
        self.write(package_path(plugin_id, version), data)

        def change(index):
            plugin = next(plugin for plugin in index["plugins"] if plugin["id"] == plugin_id)
            entry = next(entry for entry in plugin["versions"] if entry["version"] == version)
            entry["package"]["sha256"] = hashlib.sha256(data).hexdigest()
            entry["package"]["size"] = len(data)

        self.republish("index", change)

    def republish(
        self,
        kind: MarketFileKind,
        change: Callable[[dict], None],
        signed_with: SecretKey | None = None,
        index_names_it: bool = True,
    ) -> None:
        """Edit one JSON file as a market operator would, raise its sequence, and sign it with the
        SDK (`signed_with`, else the market's key). `change` must leave the file valid.

        A new revocations.json is followed, as a real market follows it, by a new index.json
        that names it (`revocations_sequence`), signed with the market's key; `index_names_it`
        False leaves the index as it was, naming the older list.
        """
        market_file = MARKET_FILES[kind]
        document = json.loads(self.read(market_file.name))
        change(document)
        if "sequence" in document:
            document["sequence"] += 1
        raw = json.dumps(document, indent=2).encode("utf-8")
        signature = sign_market_file(kind, raw, signed_with or self.secret_key)
        self.write(market_file.name, raw)
        self.write(market_file.signature_name, signature.encode("utf-8"))
        if kind == "revocations" and index_names_it:
            self.republish("index", lambda index: index.update(revocations_sequence=document["sequence"]))

    def snapshot(self, *kinds: MarketFileKind) -> dict[str, bytes]:
        """The files of `kinds` and their signatures as they are now, for `restore`."""
        names = [name for kind in kinds for name in (MARKET_FILES[kind].name, MARKET_FILES[kind].signature_name)]
        return {name: self.read(name) for name in names}

    def restore(self, snapshot: dict[str, bytes]) -> None:
        """Serve the files of a `snapshot` again, as a host replaying older signed files would."""
        for name, data in snapshot.items():
            self.write(name, data)

    def republish_unreadable_index(self, change: Callable[[dict], None]) -> None:
        """Edit `index.json` so some entries break a rule (written for a newer EpicStaff, say),
        raise its sequence, and sign it with the market's key. `change` must keep the file's
        own fields valid, or the whole file is refused."""
        document = json.loads(self.read("index.json"))
        change(document)
        document["sequence"] += 1
        self.sign_index_by_hand(json.dumps(document, indent=2).encode("utf-8"), document["sequence"])

    def sign_index_by_hand(self, raw: bytes, sequence: int) -> None:
        """Publish `raw` as `index.json`, whatever it holds, with a valid signature over it whose
        trusted comment names `sequence`."""
        signature = sign(
            raw,
            self.secret_key,
            trusted_comment=index_trusted_comment(sequence, raw),
            untrusted_comment="signed by hand",
        )
        self.write("index.json", raw)
        self.write("index.json.minisig", signature.encode("utf-8"))

    def rotate_key(self, new_secret_key: SecretKey) -> None:
        """Announce `new_secret_key` as the market's next key, as `market rotate-key` does:
        market.json lists the current key as retiring and the new one as active, signed with the
        current key, which keeps signing until `finish_rotation`."""
        market_folder.rotate_key(self.directory, self.secret_key, new_secret_key.public_key)

    def finish_rotation(self, new_secret_key: SecretKey) -> None:
        """Finish the rotation as `market finish-rotation` does: packages, index, revocations and
        market.json re-signed with `new_secret_key`, which signs from now on."""
        market_folder.finish_rotation(self.directory, new_secret_key)
        self.secret_key = new_secret_key

    def read(self, name: str) -> bytes:
        return (self.directory / name).read_bytes()

    def write(self, name: str, data: bytes) -> None:
        (self.directory / name).write_bytes(data)


class MarketServer:
    """Serves a market folder at `MARKET_URL` as a static host would, and records each request.

    `answers` replaces what one file name answers with: an `httpx.Response`, or a callable
    taking the request. With a `read_token` it is a private market's host: every request
    without `Authorization: Bearer <read_token>` is answered 401, except for paths starting
    with one of `open_paths` (`("packages/weather/media/",)` serves that plugin's images to
    anyone, as a host exempting images does).
    """

    def __init__(
        self, folder: MarketFolder, base_url: str = MARKET_URL, read_token: str | None = None,
        open_paths: tuple[str, ...] = (),
    ):
        self.folder = folder
        self.base_url = base_url
        self.read_token = read_token
        self.open_paths = open_paths
        self.answers: dict[str, object] = {}
        self.requests: list[httpx.Request] = []
        # The `MarketNetworkAccess` each fetcher was made with, in order.
        self.accesses: list = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if not url.startswith(self.base_url):
            return httpx.Response(404)
        name = url.removeprefix(self.base_url)
        if (
            self.read_token is not None
            and request.headers.get("authorization") != f"Bearer {self.read_token}"
            and not name.startswith(self.open_paths)
        ):
            return httpx.Response(401)
        answer = self.answers.get(name)
        if callable(answer):
            return answer(request)
        if answer is not None:
            return answer
        path = self.folder.directory / name
        if not path.is_file():
            return httpx.Response(404)
        return httpx.Response(200, content=path.read_bytes())

    def transport(self, budget=None, access=None) -> httpx.MockTransport:
        """Stands in for `market_transport(budget, access)`; served from memory, so no time limit
        and no address or certificate rule applies. `access` is recorded in `accesses`."""
        self.accesses.append(access)
        return httpx.MockTransport(self.handle)

    @property
    def requested_names(self) -> list[str]:
        return [str(request.url).removeprefix(self.base_url) for request in self.requests]


def serve_markets(monkeypatch, *servers: MarketServer) -> None:
    """Send every market fetch to whichever of `servers` serves its URL; 404 for any other URL."""

    def handle(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        server = next((server for server in servers if url.startswith(server.base_url)), None)
        if server is None:
            return httpx.Response(404)
        return server.handle(request)

    monkeypatch.setattr("plugins.market.market_fetcher.market_transport", lambda budget=None, access=None: httpx.MockTransport(handle))


def run_sync(source_id: int, requested_by: int | None = None, job: MarketSyncJob | None = None) -> None:
    """Sync the source now, in this process, as the background worker does for its stream entry.

    The source is marked queued first, as Sync now or a tick marks it; the job then claims it,
    syncs, releases it and sends the stale alert if one is due.
    """
    MarketSource.objects.filter(pk=source_id, sync_started_at__isnull=True).update(sync_queued_at=timezone.now())
    (job or MarketSyncJob()).run(source_id, requested_by=requested_by)


REVOKED_AT = "2026-11-01T12:00:00Z"
REVOCATION_REASON = "A flaw lets it read other organizations' data."


def revoke(
    plugin_id: str, versions: list[str] | str, reason: str = REVOCATION_REASON,
    replacement_version: str | None = None, revoked_at: str = REVOKED_AT,
) -> Callable[[dict], None]:
    """A change for `MarketFolder.republish("revocations", ...)` that withdraws `versions` (or `"*"`)."""

    def change(document):
        revocation = {
            "plugin_id": plugin_id,
            "versions": versions,
            "reason": reason,
            "revoked_at": revoked_at,
        }
        if replacement_version is not None:
            revocation["replacement_version"] = replacement_version
        document["revocations"].append(revocation)

    return change


def deprecate(plugin_id: str, version: str, message: str | None) -> Callable[[dict], None]:
    """A change for `MarketFolder.republish("index", ...)` that deprecates `version` of the
    plugin with `message`, or withdraws its deprecation with None, as a market operator does."""

    def change(document):
        plugin = next(plugin for plugin in document["plugins"] if plugin["id"] == plugin_id)
        entry = next(entry for entry in plugin["versions"] if entry["version"] == version)
        if message is None:
            entry.pop("deprecated", None)
        else:
            entry["deprecated"] = {"message": message}

    return change


def set_listed(plugin_id: str, listed: bool) -> Callable[[dict], None]:
    """A change for `MarketFolder.republish("index", ...)` that unlists the plugin, or lists it
    again, keeping every version: what a market's unlist publishes."""

    def change(document):
        plugin = next(plugin for plugin in document["plugins"] if plugin["id"] == plugin_id)
        plugin["listed"] = listed

    return change


def set_include_beta(client, source_id: int, include: bool) -> dict:
    """Opt the source in to its beta versions, or out, through the API as a SuperAdmin; the source."""
    response = client.patch(f"{SOURCES_URL}{source_id}/", {"include_beta": include}, format="json")
    assert response.status_code == 200, response.content
    return response.json()


def package_path(plugin_id: str = "weather", version: str = "0.1.0") -> str:
    """Where `market add` puts a package, relative to the market's base URL."""
    return f"packages/{plugin_id}/{version}.esplugin"


def flip_one_byte(data: bytes, offset: int | None = None) -> bytes:
    """`data` with one byte changed, keeping it valid JSON text where `offset` lands in a string."""
    position = len(data) // 2 if offset is None else offset
    changed = bytearray(data)
    changed[position] = ord("X") if changed[position] != ord("X") else ord("Y")
    return bytes(changed)


@pytest.fixture
def sync_stream():
    """The Redis the sync entries go to, in memory: a `fakeredis` client whose
    `plugin_market.sync_requests` entries `sync_entries` lists."""
    client = fakeredis.FakeRedis(decode_responses=True)
    with patch.object(RedisService(), "_redis_client", client):
        yield client


def sync_entries(client) -> list[dict]:
    """The fields of every entry on the plugin market sync stream, oldest first."""
    return [fields for _entry_id, fields in client.xrange("plugin_market.sync_requests")]


@pytest.fixture
def market_key() -> SecretKey:
    return generate_secret_key()


@pytest.fixture
def market(tmp_path_factory, market_key) -> MarketFolder:
    """An empty market, signed with `market_key`, in a directory of its own."""
    return MarketFolder(tmp_path_factory.mktemp("market-source") / "market", market_key)


@pytest.fixture
def media_store(monkeypatch) -> InMemoryPackageStore:
    """Stands in for the package bucket the listings' images are stored in."""
    store = InMemoryPackageStore()
    monkeypatch.setattr("plugins.market.market_media_service.get_package_store", lambda: store)
    return store


@pytest.fixture
def market_server(market, monkeypatch) -> MarketServer:
    """`market` served at `MARKET_URL`: every market fetch goes to it, none to the network."""
    server = MarketServer(market)
    monkeypatch.setattr("plugins.market.market_fetcher.market_transport", server.transport)
    return server


SOURCES_URL = "/api/admin/plugin-market-sources/"
STORE_INSTALL_URL = "/api/admin/plugin-store/install/"
PACKAGES_URL = "/api/admin/plugins/packages/"


def add_source(client, market_key: SecretKey, url: str = MARKET_URL) -> int:
    """Add the market at `url` as a source through the API, as a SuperAdmin; its id."""
    response = client.post(SOURCES_URL, {"url": url, "public_key": market_key.public_key.to_text()}, format="json")
    assert response.status_code == 201, response.content
    return response.json()["id"]


def install_and_approve(client, source_id: int, version: str, capture, plugin_identifier: str = "weather") -> dict:
    """Install `version` of the plugin from the source through the Store and approve it (an upgrade
    when it is installed, acknowledging any new access), as a SuperAdmin; the plugin's detail."""
    review = client.post(
        STORE_INSTALL_URL,
        {"source_id": source_id, "plugin_identifier": plugin_identifier, "version": version},
        format="json",
    )
    assert review.status_code == 201, review.content
    upgrade_review = review.json()["upgrade"]
    with capture(execute=True):
        response = client.post(
            f"{PACKAGES_URL}{review.json()['id']}/approve/",
            {
                "reviewed_against_package_id": upgrade_review["baseline_package_id"] if upgrade_review else None,
                "access_growth_acknowledged": True,
            },
            format="json",
        )
    assert response.status_code in (200, 202), response.content
    return response.json()


def revoke_and_sync(market: MarketFolder, source_id: int, plugin_id: str, versions: list[str] | str, **revocation) -> None:
    """Publish a revocation of `versions` of the plugin, as a market operator would, then sync the
    source in this process as the worker does; `revocation` as `revoke` takes it."""
    market.republish("revocations", revoke(plugin_id, versions, **revocation))
    run_sync(source_id)
    assert MarketSource.objects.get(pk=source_id).sync_status == "ok"


class FailingBackend(BaseEmailBackend):
    """A relay that refuses every message."""

    def send_messages(self, email_messages):
        raise smtplib.SMTPRecipientsRefused({"refused@example.com": (550, b"no such user")})


FAILING_EMAIL_BACKEND = "tests.plugins_tests.market_helpers.FailingBackend"


@pytest.fixture
def smtp_relay(settings):
    """A configured relay (DJANGO_EMAIL_HOST set), delivering into `mail.outbox`."""
    settings.EMAIL_HOST = "smtp.example"
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    return settings


@pytest.fixture
def superadmins(superadmin_user, superadmin, django_user_model):
    """Two active Superadmins with an address, one inactive, one without an address, a member."""
    django_user_model.objects.create_user(email="retired@example.com", password="x" * 16, is_superadmin=True, is_active=False)
    no_address = django_user_model.objects.create_user(email="no-address@example.com", password="x" * 16, is_superadmin=True)
    django_user_model.objects.filter(pk=no_address.pk).update(email="")
    django_user_model.objects.create_user(email="member@example.com", password="x" * 16)
    return {superadmin_user.email, superadmin.email}
