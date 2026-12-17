"""Who may read a market: `market init --access` and `market_folder.set_access` write
`market.json`'s `access`, signed with a key that may publish, and every refusal leaves the folder
byte for byte as it was."""

import json

import jsonschema
import pytest

from plugin_fixtures import REPO_ROOT
from epicstaff_store.cli.main import main
from epicstaff_plugin.market_folder import MarketFolderError, MarketMetadata, initialise, rotate_key, set_access
from epicstaff_plugin.market_signing import read_market_file
from epicstaff_plugin.signing import generate_secret_key

MARKET_SCHEMA = REPO_ROOT / "docs" / "plugins" / "reference" / "market" / "market.schema.json"


@pytest.fixture
def market_key():
    return generate_secret_key()


@pytest.fixture
def key_path(tmp_path, market_key):
    path = tmp_path / "market.key"
    path.write_text(market_key.to_file_text())
    return path


@pytest.fixture
def market(tmp_path, market_key):
    folder = tmp_path / "market"
    initialise(folder, market_key, MarketMetadata(name="Acme market"))
    return folder


def _market(folder):
    return json.loads((folder / "market.json").read_text())


def _snapshot(folder):
    return {str(path.relative_to(folder)): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def _verified_market(folder, keys):
    return read_market_file(
        "market", (folder / "market.json").read_bytes(), (folder / "market.json.minisig").read_bytes(), keys
    )


@pytest.mark.parametrize(("options", "access"), [([], "public"), (["--access", "token"], "token")])
def test_init_writes_the_access_it_is_given(tmp_path, key_path, options, access):
    folder = tmp_path / "new"

    assert main(["market", "init", str(folder), "--key", str(key_path), "--name", "Acme", *options]) == 0

    assert _market(folder)["access"] == access
    jsonschema.Draft202012Validator(json.loads(MARKET_SCHEMA.read_text())).validate(_market(folder))


def test_set_access_changes_only_market_json_signed_with_the_publishing_key(market, market_key):
    before = _snapshot(market)

    document = set_access(market, market_key, "token")

    assert document.access == "token"
    assert _verified_market(market, [market_key.public_key]).document.access == "token"
    after = _snapshot(market)
    assert {name for name in before if before[name] != after[name]} == {"market.json", "market.json.minisig"}


def test_set_access_back_to_public(market, market_key):
    set_access(market, market_key, "token")

    assert set_access(market, market_key, "public").access == "public"


def test_set_access_with_a_key_that_may_not_publish_leaves_the_folder_as_it_was(market):
    before = _snapshot(market)

    with pytest.raises(MarketFolderError, match="is not an active signing key of this market"):
        set_access(market, generate_secret_key(), "token")

    assert _snapshot(market) == before


def test_set_access_during_a_rotation_is_signed_by_the_retiring_key_and_keeps_the_rotation(market, market_key):
    new_key = generate_secret_key()
    rotate_key(market, market_key, new_key.public_key)
    keys_before = _market(market)["signing_keys"]

    set_access(market, market_key, "token")

    assert _market(market)["signing_keys"] == keys_before
    assert _verified_market(market, [market_key.public_key]).signed_by == market_key.public_key


def test_cli_set_access_prints_the_access_and_the_key(market, market_key, key_path, capsys):
    assert main(["market", "set-access", str(market), "--key", str(key_path), "--access", "token"]) == 0

    assert capsys.readouterr().out.splitlines() == [
        "market 'Acme market' access: token",
        f"key id: {market_key.public_key.display_id}",
        f"fingerprint: {market_key.public_key.fingerprint}",
    ]


def test_cli_set_access_with_a_key_that_may_not_publish_is_a_usage_error(market, tmp_path, capsys):
    stranger = tmp_path / "stranger.key"
    stranger.write_text(generate_secret_key().to_file_text())
    before = _snapshot(market)

    assert main(["market", "set-access", str(market), "--key", str(stranger), "--access", "token"]) == 2

    assert "is not an active signing key of this market" in capsys.readouterr().err
    assert _snapshot(market) == before


def test_cli_set_access_refuses_an_unknown_access(market, key_path, capsys):
    with pytest.raises(SystemExit) as exited:
        main(["market", "set-access", str(market), "--key", str(key_path), "--access", "private"])

    assert exited.value.code == 2
