"""A really signed market folder, built with the SDK's `market_folder`, served by `httpx.MockTransport`.

The folder is what `epicstaff-plugin market init` and `market add` write, so a sync that accepts
it accepts what a market operator publishes. Only `sign_index_by_hand` (and
`republish_unreadable_index`, which uses it) signs by hand: the SDK refuses to sign an index this
EpicStaff cannot read, as a market's own tools must.
"""

import json
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from epicstaff_plugin import market_folder
from epicstaff_plugin.contracts.market import MARKET_FILES, MarketFileKind
from epicstaff_plugin.market_folder import ListingOptions, MarketMetadata
from epicstaff_plugin.market_signing import index_trusted_comment, sign_market_file
from epicstaff_plugin.signing import SecretKey, generate_secret_key, sign

from tests.plugins_tests.package_builder import build_package, sample_manifest

MARKET_HOST = "market.example"
MARKET_URL = f"https://{MARKET_HOST}/epicstaff/"
MARKET_NAME = "Example market"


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

    def publish(self, plugin_id: str = "weather", version: str = "0.1.0", **options) -> None:
        """Add a package of `plugin_id` at `version` the way `market add` does."""
        manifest = sample_manifest(id=plugin_id, version=version, name=plugin_id.capitalize())
        package_path = self.directory.parent / f"{plugin_id}-{version}.esplugin"
        package_path.write_bytes(build_package(manifest=manifest))
        market_folder.add_package(self.directory, package_path, self.secret_key, ListingOptions(**options))

    def republish(
        self, kind: MarketFileKind, change: Callable[[dict], None], signed_with: SecretKey | None = None
    ) -> None:
        """Edit one JSON file as a market operator would, raise its sequence, and sign it with the
        SDK (`signed_with`, else the market's key). `change` must leave the file valid."""
        market_file = MARKET_FILES[kind]
        document = json.loads(self.read(market_file.name))
        change(document)
        if "sequence" in document:
            document["sequence"] += 1
        raw = json.dumps(document, indent=2).encode("utf-8")
        signature = sign_market_file(kind, raw, signed_with or self.secret_key)
        self.write(market_file.name, raw)
        self.write(market_file.signature_name, signature.encode("utf-8"))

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

    def read(self, name: str) -> bytes:
        return (self.directory / name).read_bytes()

    def write(self, name: str, data: bytes) -> None:
        (self.directory / name).write_bytes(data)


class MarketServer:
    """Serves a market folder at `MARKET_URL` as a static host would, and records each request.

    `answers` replaces what one file name answers with: an `httpx.Response`, or a callable
    taking the request.
    """

    def __init__(self, folder: MarketFolder, base_url: str = MARKET_URL):
        self.folder = folder
        self.base_url = base_url
        self.answers: dict[str, object] = {}
        self.requests: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if not url.startswith(self.base_url):
            return httpx.Response(404)
        name = url.removeprefix(self.base_url)
        answer = self.answers.get(name)
        if callable(answer):
            return answer(request)
        if answer is not None:
            return answer
        path = self.folder.directory / name
        if not path.is_file():
            return httpx.Response(404)
        return httpx.Response(200, content=path.read_bytes())

    def transport(self, budget=None) -> httpx.MockTransport:
        """Stands in for `market_transport(budget)`; served from memory, so no time limit applies."""
        return httpx.MockTransport(self.handle)

    @property
    def requested_names(self) -> list[str]:
        return [str(request.url).removeprefix(self.base_url) for request in self.requests]


def flip_one_byte(data: bytes, offset: int | None = None) -> bytes:
    """`data` with one byte changed, keeping it valid JSON text where `offset` lands in a string."""
    position = len(data) // 2 if offset is None else offset
    changed = bytearray(data)
    changed[position] = ord("X") if changed[position] != ord("X") else ord("Y")
    return bytes(changed)


@pytest.fixture
def market_key() -> SecretKey:
    return generate_secret_key()


@pytest.fixture
def market(tmp_path_factory, market_key) -> MarketFolder:
    """An empty market, signed with `market_key`, in a directory of its own."""
    return MarketFolder(tmp_path_factory.mktemp("market-source") / "market", market_key)


@pytest.fixture
def market_server(market, monkeypatch) -> MarketServer:
    """`market` served at `MARKET_URL`: every market fetch goes to it, none to the network."""
    server = MarketServer(market)
    monkeypatch.setattr("plugins.market.market_fetcher.market_transport", server.transport)
    return server
