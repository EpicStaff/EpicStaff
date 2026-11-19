"""`epicstaff-plugin market`: keygen, init and add build a signed market folder that is valid
against the published schemas and that `market check` accepts as EpicStaff would; a refused
add leaves the folder as it was."""

import hashlib
import json
import re
import shutil

import jsonschema
import pytest

from conftest import REPO_ROOT
from epicstaff_plugin.cli.main import main
from epicstaff_plugin.market_signing import index_trusted_comment, sign_market_file
from epicstaff_plugin.package_layout import read_package_file
from epicstaff_plugin.signing import PublicKey, SecretKey, TrustedKey, evaluate_package_signature, sign

SCHEMA_DIRECTORY = REPO_ROOT / "docs" / "plugins" / "reference" / "market"
SIGNED_FILES = {
    "market.json",
    "market.json.minisig",
    "index.json",
    "index.json.minisig",
    "revocations.json",
    "revocations.json.minisig",
}
COMMIT = "0123456789abcdef0123456789abcdef01234567"


def _keygen(prefix, capsys):
    assert main(["keygen", "--out", str(prefix)]) == 0
    capsys.readouterr()
    return PublicKey.from_text(prefix.with_suffix(".pub").read_text())


@pytest.fixture
def market_key(tmp_path, capsys):
    """The market's key pair, as (secret key path, public key)."""
    prefix = tmp_path / "keys" / "market"
    prefix.parent.mkdir()
    return prefix.with_suffix(".key"), _keygen(prefix, capsys)


@pytest.fixture
def market(tmp_path, market_key, capsys):
    """An initialised, empty market folder."""
    folder = tmp_path / "market"
    assert main(["market", "init", str(folder), "--key", str(market_key[0]), "--name", "Acme market"]) == 0
    capsys.readouterr()
    return folder


def _pack(plugin_source, tmp_path, version="0.1.0"):
    source, spa = plugin_source
    manifest = json.loads((source / "manifest.json").read_text())
    manifest["version"] = version
    (source / "manifest.json").write_text(json.dumps(manifest))
    output = tmp_path / f"weather-{version}.esplugin"
    assert main(["pack", str(source), "--spa-dir", str(spa), "--out", str(output)]) == 0
    return output


@pytest.fixture
def package(plugin_source, tmp_path, capsys):
    path = _pack(plugin_source, tmp_path)
    capsys.readouterr()
    return path


def _add(market, package, key_path, *options):
    return main(["market", "add", str(market), str(package), "--key", str(key_path), *options])


def _snapshot(folder):
    return {str(path.relative_to(folder)): path.read_bytes() if path.is_file() else None for path in folder.rglob("*")}


def _index(market):
    return json.loads((market / "index.json").read_text())


def test_init_and_add_build_a_signed_market_valid_against_the_published_schemas(market, package, market_key, capsys):
    key_path, public_key = market_key

    assert _add(market, package, key_path, "--repository", "https://github.com/acme/weather", "--commit", COMMIT) == 0

    output = capsys.readouterr().out.splitlines()
    files = {str(path.relative_to(market)) for path in market.rglob("*") if path.is_file()}
    assert files == SIGNED_FILES | {"packages/weather/0.1.0.esplugin"}
    for kind in ("market", "index", "revocations"):
        schema = json.loads((SCHEMA_DIRECTORY / f"{kind}.schema.json").read_text())
        jsonschema.Draft202012Validator(schema).validate(json.loads((market / f"{kind}.json").read_text()))
    assert output == [
        "added weather 0.1.0 as packages/weather/0.1.0.esplugin (index sequence 2)",
        f"key id: {public_key.display_id}",
        f"fingerprint: {public_key.fingerprint}",
    ]


def test_init_prints_the_key_id_next_to_its_fingerprint(tmp_path, market_key, capsys):
    key_path, public_key = market_key

    assert main(["market", "init", str(tmp_path / "new"), "--key", str(key_path), "--name", "Acme"]) == 0

    assert capsys.readouterr().out.splitlines()[1:] == [
        f"key id: {public_key.display_id}",
        f"fingerprint: {public_key.fingerprint}",
    ]


def test_the_published_package_is_trusted_with_the_market_key_and_matches_the_index(market, package, market_key):
    key_path, public_key = market_key

    _add(market, package, key_path)

    entry = _index(market)["plugins"][0]["versions"][0]["package"]
    published = market / entry["path"]
    archive = read_package_file(published)
    verdict = evaluate_package_signature(
        archive.contents, "weather", "0.1.0", archive.signature, [TrustedKey(name="market", public_key=public_key)]
    )
    assert verdict.trust == "trusted"
    assert entry["sha256"] == hashlib.sha256(published.read_bytes()).hexdigest()
    assert entry["size"] == published.stat().st_size


def test_the_index_entry_is_copied_from_the_manifest_and_the_options(market, package, market_key, tmp_path):
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text("## 0.1.0\n\n- First release.\n")

    _add(
        market,
        package,
        market_key[0],
        "--summary",
        "Forecasts in EpicStaff.",
        "--channel",
        "beta",
        "--changelog",
        str(changelog),
        "--repository",
        "https://github.com/acme/weather",
        "--commit",
        COMMIT,
        "--tag",
        "v0.1.0",
    )

    plugin = _index(market)["plugins"][0]
    version = plugin["versions"][0]
    assert (plugin["id"], plugin["name"], plugin["summary"]) == ("weather", "Weather", "Forecasts in EpicStaff.")
    assert plugin["repository"] == "https://github.com/acme/weather"
    assert (version["channel"], version["changelog"]) == ("beta", "## 0.1.0\n\n- First release.\n")
    assert version["source"] == {"repository": "https://github.com/acme/weather", "commit": COMMIT, "tag": "v0.1.0"}
    assert version["platform"] == {"frame_protocol": 1, "gateway_context": 1, "hook_api": 1}
    assert [permission["action"] for permission in version["user_permissions"]] == ["read"]


def test_the_summary_defaults_to_the_shortened_manifest_description(plugin_source, market, market_key, tmp_path, capsys):
    source, _ = plugin_source
    manifest = json.loads((source / "manifest.json").read_text())
    manifest["description"] = "Forecast " * 17 + "Weather " + "x" * 30
    (source / "manifest.json").write_text(json.dumps(manifest))
    package = _pack(plugin_source, tmp_path)

    _add(market, package, market_key[0])

    # 159 characters fit before the ellipsis; the cut goes back to the last whole word.
    assert _index(market)["plugins"][0]["summary"] == "Forecast " * 16 + "Forecast\N{HORIZONTAL ELLIPSIS}"


def test_a_second_version_raises_the_sequence_and_lists_newest_first(plugin_source, market, package, market_key, tmp_path, capsys):
    _add(market, package, market_key[0], "--summary", "Kept summary.")
    newer = _pack(plugin_source, tmp_path, version="0.2.0")

    assert _add(market, newer, market_key[0]) == 0

    index = _index(market)
    assert index["sequence"] == 3
    assert [version["version"] for version in index["plugins"][0]["versions"]] == ["0.2.0", "0.1.0"]
    assert index["plugins"][0]["summary"] == "Kept summary."
    assert (market / "packages" / "weather" / "0.2.0.esplugin").is_file()


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ([], "weather 0.1.0 is already listed"),
        (["--summary", "x" * 161], None),
    ],
    ids=["version already listed", "summary too long"],
)
def test_a_refused_add_writes_nothing(market, package, market_key, options, message, capsys):
    if message:
        _add(market, package, market_key[0])
    before = _snapshot(market)
    capsys.readouterr()

    exit_code = _add(market, package, market_key[0], *options)

    captured = capsys.readouterr()
    assert exit_code == (2 if message else 1)
    assert _snapshot(market) == before
    if message:
        assert message in captured.err
    else:
        assert captured.out.startswith("index.plugins[0].summary: ")


def test_an_invalid_package_writes_nothing(market, market_key, tmp_path, capsys):
    broken = tmp_path / "broken.esplugin"
    broken.write_bytes(b"not a zip archive")
    before = _snapshot(market)

    assert _add(market, broken, market_key[0]) == 1

    assert _snapshot(market) == before
    assert capsys.readouterr().out == "package: is not a zip archive\n"


def test_a_key_that_is_not_the_market_s_writes_nothing(market, package, tmp_path, capsys):
    other_prefix = tmp_path / "other"
    _keygen(other_prefix, capsys)
    before = _snapshot(market)

    assert _add(market, package, other_prefix.with_suffix(".key")) == 2

    assert _snapshot(market) == before
    assert "is not an active signing key of this market" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (["--commit", COMMIT], "a commit needs the repository it is in"),
        (["--repository", "https://github.com/acme/weather", "--tag", "v1"], "a tag needs the commit it names"),
    ],
)
def test_source_options_that_do_not_go_together_are_usage_errors(market, package, market_key, options, message, capsys):
    before = _snapshot(market)

    assert _add(market, package, market_key[0], *options) == 2

    assert message in capsys.readouterr().err
    assert _snapshot(market) == before


@pytest.mark.parametrize("days", ["0", "366", "soon"])
def test_valid_for_days_is_1_to_365(market, package, market_key, days, capsys):
    with pytest.raises(SystemExit) as exited:
        _add(market, package, market_key[0], "--valid-for-days", days)

    assert exited.value.code == 2


def test_init_refuses_a_folder_that_holds_a_market(market, market_key, capsys):
    before = _snapshot(market)

    assert main(["market", "init", str(market), "--key", str(market_key[0]), "--name", "Other"]) == 2

    assert "already holds a market" in capsys.readouterr().err
    assert _snapshot(market) == before


def test_add_to_a_folder_that_is_not_a_market_is_a_usage_error(tmp_path, package, market_key, capsys):
    assert _add(tmp_path / "empty", package, market_key[0]) == 2
    assert "is not a market folder" in capsys.readouterr().err


def test_check_passes_on_a_published_market_and_names_its_key(market, package, market_key, capsys):
    _add(market, package, market_key[0])
    capsys.readouterr()

    assert main(["market", "check", str(market)]) == 0

    assert capsys.readouterr().out.splitlines() == [
        "valid: market 'Acme market', index sequence 2 (1 plugins, 1 versions), revocations sequence 1",
        f"key id: {market_key[1].display_id}",
        f"fingerprint: {market_key[1].fingerprint}",
    ]


@pytest.mark.parametrize(
    ("file", "flipped", "loc"),
    [
        # In the market's name or a timestamp, so the file stays valid JSON and only the
        # signature can tell.
        ("market.json", b"Acme", "market.json.minisig"),
        ("index.json", b"Acme", "index.json.minisig"),
        ("revocations.json", b"20", "revocations.json.minisig"),
        ("packages/weather/0.1.0.esplugin", None, "packages/weather/0.1.0.esplugin"),
    ],
)
def test_check_fails_after_one_byte_of_a_file_is_flipped(market, package, market_key, file, flipped, loc, capsys):
    _add(market, package, market_key[0])
    path = market / file
    data = bytearray(path.read_bytes())
    data[data.index(flipped) if flipped else len(data) // 2] ^= 0x01
    path.write_bytes(bytes(data))
    capsys.readouterr()

    assert main(["market", "check", str(market)]) == 1

    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "invalid"
    assert any(line.startswith(f"{loc}: ") for line in lines[1:])


def test_check_fails_when_a_listed_package_is_missing(market, package, market_key, capsys):
    _add(market, package, market_key[0])
    (market / "packages" / "weather" / "0.1.0.esplugin").unlink()
    capsys.readouterr()

    assert main(["market", "check", str(market)]) == 1

    assert "packages/weather/0.1.0.esplugin: is missing or not a regular file" in capsys.readouterr().out


def test_check_fails_when_a_listed_package_is_signed_with_another_key(market, package, market_key, tmp_path, capsys):
    _add(market, package, market_key[0])
    other_prefix = tmp_path / "other"
    _keygen(other_prefix, capsys)
    published = market / "packages" / "weather" / "0.1.0.esplugin"
    assert main(["sign", str(published), "--key", str(other_prefix.with_suffix(".key"))]) == 0
    # The index lists the re-signed file, so only the package's signature can tell.
    index = _index(market)
    index["plugins"][0]["versions"][0]["package"].update(
        sha256=hashlib.sha256(published.read_bytes()).hexdigest(), size=published.stat().st_size
    )
    raw = (json.dumps(index, indent=2) + "\n").encode("utf-8")
    (market / "index.json").write_bytes(raw)
    secret_key = SecretKey.from_file_text(market_key[0].read_text())
    (market / "index.json.minisig").write_text(sign_market_file("index", raw, secret_key))
    capsys.readouterr()

    assert main(["market", "check", str(market)]) == 1

    assert "packages/weather/0.1.0.esplugin: is not signed with a market key" in capsys.readouterr().out


@pytest.mark.parametrize("kind", ["index", "revocations"])
def test_check_fails_when_a_file_names_another_market(market, market_key, kind, capsys):
    # Validly signed with the market's key, as a list replayed from another market sharing the
    # key would be.
    document = json.loads((market / f"{kind}.json").read_text())
    document["market"] = "Other market"
    raw = (json.dumps(document, indent=2) + "\n").encode("utf-8")
    (market / f"{kind}.json").write_bytes(raw)
    secret_key = SecretKey.from_file_text(market_key[0].read_text())
    (market / f"{kind}.json.minisig").write_text(sign_market_file(kind, raw, secret_key))
    capsys.readouterr()

    assert main(["market", "check", str(market)]) == 1

    assert f"{kind}.market: is 'Other market', but the market is 'Acme market'" in capsys.readouterr().out


def _list_a_plugin_for_a_newer_epicstaff(market, market_key):
    """Add a plugin whose only version needs hook API 2, signed by hand as a newer SDK would:
    EpicStaff skips it, so only the market's own strictness can catch it."""
    index = _index(market)
    newer_version = {**index["plugins"][0]["versions"][0], "version": "1.0.0"}
    newer_version["platform"] = {**newer_version["platform"], "hook_api": 2}
    index["plugins"].append({**index["plugins"][0], "id": "radar", "versions": [newer_version]})
    index["sequence"] += 1
    raw = (json.dumps(index, indent=2) + "\n").encode("utf-8")
    secret_key = SecretKey.from_file_text(market_key[0].read_text())
    signature = sign(
        raw, secret_key, trusted_comment=index_trusted_comment(index["sequence"], raw), untrusted_comment="newer sdk"
    )
    (market / "index.json").write_bytes(raw)
    (market / "index.json.minisig").write_text(signature)


def test_check_fails_on_an_index_entry_epicstaff_would_skip(market, package, market_key, capsys):
    _add(market, package, market_key[0])
    _list_a_plugin_for_a_newer_epicstaff(market, market_key)
    capsys.readouterr()

    assert main(["market", "check", str(market)]) == 1

    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "invalid"
    assert [line.split(": ")[0] for line in lines[1:]] == ["index.plugins[1].versions[0].platform.hook_api"]


def test_add_refuses_an_index_with_an_entry_epicstaff_would_skip_and_writes_nothing(
    plugin_source, market, package, market_key, tmp_path, capsys
):
    _add(market, package, market_key[0])
    _list_a_plugin_for_a_newer_epicstaff(market, market_key)
    newer_package = _pack(plugin_source, tmp_path, version="0.2.0")
    before = _snapshot(market)
    capsys.readouterr()

    assert _add(market, newer_package, market_key[0]) == 1

    assert "index.plugins[1].versions[0].platform.hook_api: " in capsys.readouterr().out
    assert _snapshot(market) == before


@pytest.fixture
def backend_source(tmp_path):
    """A copy of the Weather sample (a backend) and a built SPA, as (source, spa)."""
    source = tmp_path / "weather-backend"
    shutil.copytree(REPO_ROOT / "plugin-samples" / "weather", source, ignore=shutil.ignore_patterns("spa", "__pycache__"))
    lock = source / "backend" / "requirements.lock"
    # Packing without --local-wheel needs the lock to pin the SDK itself.
    lock.write_text(lock.read_text() + f"epicstaff-plugin==0.1.0 --hash=sha256:{'0' * 64}\n")
    spa = tmp_path / "backend-dist"
    spa.mkdir()
    (spa / "index.html").write_text("<!doctype html><title>Weather</title>")
    return source, spa


@pytest.mark.parametrize(("count", "added"), [(100, True), (101, False)])
def test_add_refuses_a_manifest_with_more_access_declarations_than_a_market_lists(
    backend_source, market, market_key, tmp_path, count, added, capsys
):
    source, _spa = backend_source
    manifest = json.loads((source / "manifest.json").read_text())
    manifest["access"] = [
        {"resource_type": f"type_{position}", "actions": ["read"], "reason": "Reads it."} for position in range(count)
    ]
    (source / "manifest.json").write_text(json.dumps(manifest))
    package = _pack(backend_source, tmp_path, version=manifest["version"])
    before = _snapshot(market)
    capsys.readouterr()

    exit_code = _add(market, package, market_key[0])

    if added:
        assert exit_code == 0
    else:
        assert exit_code == 1
        assert "manifest.access: declares 101 resource types; a market lists at most 100" in capsys.readouterr().out
        assert _snapshot(market) == before


def test_init_names_the_market_in_the_index_and_the_revocations(market):
    assert json.loads((market / "index.json").read_text())["market"] == "Acme market"
    assert json.loads((market / "revocations.json").read_text())["market"] == "Acme market"


def test_init_s_index_names_the_revocations_published_with_it(market):
    assert _index(market)["revocations_sequence"] == json.loads((market / "revocations.json").read_text())["sequence"] == 1


def _publish_revocations(market, market_key, sequence):
    """Sign a revocations.json of `sequence` with the market's key and put it in the folder, leaving
    the index as it is: a newer list not yet named by an index, or an older one copied back."""
    document = json.loads((market / "revocations.json").read_text())
    document["sequence"] = sequence
    raw = (json.dumps(document, indent=2) + "\n").encode("utf-8")
    secret_key = SecretKey.from_file_text(market_key[0].read_text())
    (market / "revocations.json").write_bytes(raw)
    (market / "revocations.json.minisig").write_text(sign_market_file("revocations", raw, secret_key))


def _revocations_copied_back_under_a_newer_index(market, package, market_key):
    """Publish revocations 2 and an index naming it, then copy revocations 1 back over it, as a
    folder copied in the wrong order holds."""
    old_revocations = {name: (market / name).read_bytes() for name in ("revocations.json", "revocations.json.minisig")}
    _publish_revocations(market, market_key, 2)
    assert _add(market, package, market_key[0]) == 0
    for name, data in old_revocations.items():
        (market / name).write_bytes(data)


def test_add_names_the_folder_s_current_revocations(market, package, market_key, capsys):
    _publish_revocations(market, market_key, 4)

    assert _add(market, package, market_key[0]) == 0

    assert _index(market)["revocations_sequence"] == 4
    capsys.readouterr()
    assert main(["market", "check", str(market)]) == 0


def test_add_refuses_an_index_naming_newer_revocations_than_the_folder_holds_and_writes_nothing(
    plugin_source, market, package, market_key, tmp_path, capsys
):
    _revocations_copied_back_under_a_newer_index(market, package, market_key)
    newer_package = _pack(plugin_source, tmp_path, version="0.2.0")
    before = _snapshot(market)
    capsys.readouterr()

    assert _add(market, newer_package, market_key[0]) == 2

    assert "index.json names revocations sequence 2, but revocations.json is sequence 1" in capsys.readouterr().err
    assert _snapshot(market) == before


def test_check_refuses_revocations_older_than_the_index_names(market, package, market_key, capsys):
    _revocations_copied_back_under_a_newer_index(market, package, market_key)
    capsys.readouterr()

    assert main(["market", "check", str(market)]) == 1

    assert capsys.readouterr().out.splitlines() == [
        "invalid",
        "index.revocations_sequence: index.json names revocations sequence 2, but revocations.json is sequence 1: "
        "EpicStaff refuses this revocations.json as rolled back. Copy in the revocations.json the index names",
    ]


def test_check_reports_an_index_signed_before_the_current_revocations(market, market_key, capsys):
    _publish_revocations(market, market_key, 2)
    capsys.readouterr()

    assert main(["market", "check", str(market)]) == 1

    assert capsys.readouterr().out.splitlines() == [
        "invalid",
        "index.revocations_sequence: is 1, but revocations.json is sequence 2: the index was signed before the "
        "current revocations. Publish an index that names the current revocations.json",
    ]


def test_check_with_the_pinned_key_passes_and_with_another_key_fails(market, market_key, tmp_path, capsys):
    other = _keygen(tmp_path / "other", capsys)

    assert main(["market", "check", str(market), "--public-key", market_key[1].to_text()]) == 0
    capsys.readouterr()
    assert main(["market", "check", str(market), "--public-key", other.to_text()]) == 1

    output = capsys.readouterr().out
    assert re.search(rf"market\.json\.minisig: .*key {market_key[1].display_id}, which is not trusted", output)


def test_check_refuses_a_malformed_public_key(market, capsys):
    assert main(["market", "check", str(market), "--public-key", "RWnot-a-key"]) == 2
    assert "--public-key" in capsys.readouterr().err


def test_market_schema_writes_the_published_schemas(tmp_path, capsys):
    out_dir = tmp_path / "schemas"

    assert main(["market", "schema", "--out-dir", str(out_dir)]) == 0

    for name in ("market.schema.json", "index.schema.json", "revocations.schema.json"):
        assert (out_dir / name).read_text() == (SCHEMA_DIRECTORY / name).read_text()
