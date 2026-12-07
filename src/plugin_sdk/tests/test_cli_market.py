"""`epicstaff-plugin market`: keygen, init and add build a signed market folder that is valid
against the published schemas and that `market check` accepts as EpicStaff would; a refused
add leaves the folder as it was."""

import hashlib
import json
import re
import shutil

import jsonschema
import pytest

from conftest import ICON_SVG, REPO_ROOT
from epicstaff_plugin.cli.main import main
from epicstaff_plugin.market_signing import index_trusted_comment, revocations_trusted_comment, sign_market_file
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
        (
            ["--repository", "https://github.com/acme/weather", "--source-visibility", "private"],
            "a source visibility needs the commit it describes",
        ),
        (["--source-visibility", "public"], "a source visibility needs the commit it describes"),
    ],
)
def test_source_options_that_do_not_go_together_are_usage_errors(market, package, market_key, options, message, capsys):
    before = _snapshot(market)

    assert _add(market, package, market_key[0], *options) == 2

    assert message in capsys.readouterr().err
    assert _snapshot(market) == before


@pytest.mark.parametrize("visibility", ["private", "public"])
def test_add_labels_the_source_with_its_visibility_and_check_passes(market, package, market_key, visibility, capsys):
    options = ["--repository", "https://github.com/acme/weather", "--commit", COMMIT, "--source-visibility", visibility]

    assert _add(market, package, market_key[0], *options) == 0

    assert _index(market)["plugins"][0]["versions"][0]["source"] == {
        "repository": "https://github.com/acme/weather",
        "commit": COMMIT,
        "visibility": visibility,
    }
    capsys.readouterr()
    assert main(["market", "check", str(market)]) == 0
    assert capsys.readouterr().out.startswith("valid: ")


def test_a_source_visibility_other_than_public_or_private_is_refused_by_the_parser(market, package, market_key, capsys):
    options = ["--repository", "https://github.com/acme/weather", "--commit", COMMIT, "--source-visibility", "internal"]
    before = _snapshot(market)

    with pytest.raises(SystemExit) as exited:
        _add(market, package, market_key[0], *options)

    assert exited.value.code == 2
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


@pytest.mark.parametrize("kind", ["market", "index", "revocations"])
def test_check_reports_a_file_of_another_market_protocol(market, market_key, kind, capsys):
    # Signed by hand, as a newer SDK would sign it: this one refuses to sign another protocol.
    document = json.loads((market / f"{kind}.json").read_text())
    document["protocol"] = 2
    raw = (json.dumps(document, indent=2) + "\n").encode("utf-8")
    comment = {
        "market": "market protocol=1",
        "index": index_trusted_comment(document.get("sequence", 0), raw),
        "revocations": revocations_trusted_comment(document.get("sequence", 0), raw),
    }[kind]
    secret_key = SecretKey.from_file_text(market_key[0].read_text())
    (market / f"{kind}.json").write_bytes(raw)
    (market / f"{kind}.json.minisig").write_text(sign(raw, secret_key, trusted_comment=comment, untrusted_comment="newer sdk"))
    capsys.readouterr()

    assert main(["market", "check", str(market)]) == 1

    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "invalid"
    assert f"{kind}.protocol: is 2; this reader supports protocol 1 only" in lines[1:]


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


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 24


@pytest.fixture
def listed(market, package, market_key, capsys):
    """The market with weather 0.1.0 published."""
    assert _add(market, package, market_key[0]) == 0
    capsys.readouterr()
    return market


@pytest.fixture
def images(tmp_path):
    """An SVG icon and two screenshots on disk, as {name: path}."""
    folder = tmp_path / "images"
    folder.mkdir()
    files = {"icon.svg": ICON_SVG, "forecast.png": PNG, "radar.JPG": JPEG}
    for name, data in files.items():
        (folder / name).write_bytes(data)
    return {name: folder / name for name in files}


def _listing(market, key_path, *options):
    return main(["market", "listing", str(market), "weather", "--key", str(key_path), *options])


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def test_listing_copies_images_by_hash_and_publishes_a_signed_index_epicstaff_accepts(
    listed, market_key, images, tmp_path, capsys
):
    description = tmp_path / "DESCRIPTION.md"
    description.write_text("# Weather\n\nForecasts **for your places**.\n")
    disclosure = tmp_path / "DATA.md"
    disclosure.write_text("Sends city names to the forecast provider.\n")

    exit_code = _listing(
        listed,
        market_key[0],
        "--description", str(description),
        "--data-disclosure", str(disclosure),
        "--category", "productivity",
        "--category", "weather",
        "--tag", "forecast",
        "--homepage", "https://weather.example",
        "--support-url", "https://weather.example/help",
        "--privacy-policy-url", "https://weather.example/privacy",
        "--repository", "https://github.com/acme/weather",
        "--icon", str(images["icon.svg"]),
        "--screenshot", str(images["forecast.png"]), "The forecast for a week",
        "--screenshot", str(images["radar.JPG"]),
    )  # fmt: skip

    assert exit_code == 0
    media = "packages/weather/media"
    assert capsys.readouterr().out.splitlines()[:4] == [
        f"copied {media}/{_sha256(ICON_SVG)}.svg",
        f"copied {media}/{_sha256(PNG)}.png",
        f"copied {media}/{_sha256(JPEG)}.jpg",
        "updated the listing of weather (index sequence 3)",
    ]
    index = _index(listed)
    plugin = index["plugins"][0]
    assert index["sequence"] == 3
    assert plugin["description"] == "# Weather\n\nForecasts **for your places**.\n"
    assert plugin["data_disclosure"] == "Sends city names to the forecast provider.\n"
    assert (plugin["categories"], plugin["tags"]) == (["productivity", "weather"], ["forecast"])
    assert (plugin["homepage"], plugin["support_url"], plugin["privacy_policy_url"], plugin["repository"]) == (
        "https://weather.example",
        "https://weather.example/help",
        "https://weather.example/privacy",
        "https://github.com/acme/weather",
    )
    assert plugin["icon"] == {"path": f"{media}/{_sha256(ICON_SVG)}.svg", "sha256": _sha256(ICON_SVG), "size": len(ICON_SVG)}
    assert plugin["screenshots"] == [
        {"path": f"{media}/{_sha256(PNG)}.png", "sha256": _sha256(PNG), "size": len(PNG), "caption": "The forecast for a week"},
        {"path": f"{media}/{_sha256(JPEG)}.jpg", "sha256": _sha256(JPEG), "size": len(JPEG)},
    ]
    assert (listed / media / f"{_sha256(PNG)}.png").read_bytes() == PNG
    schema = json.loads((SCHEMA_DIRECTORY / "index.schema.json").read_text())
    jsonschema.Draft202012Validator(schema).validate(index)
    assert main(["market", "check", str(listed), "--public-key", market_key[1].to_text()]) == 0


def test_listing_keeps_the_fields_it_is_not_given_and_replaces_a_list_as_a_whole(listed, market_key, images, capsys):
    _listing(
        listed,
        market_key[0],
        "--homepage", "https://weather.example",
        "--category", "weather",
        "--screenshot", str(images["forecast.png"]),
        "--screenshot", str(images["radar.JPG"]),
    )  # fmt: skip
    capsys.readouterr()

    assert _listing(listed, market_key[0], "--category", "productivity", "--screenshot", str(images["radar.JPG"])) == 0

    plugin = _index(listed)["plugins"][0]
    assert plugin["homepage"] == "https://weather.example"
    assert plugin["categories"] == ["productivity"]
    assert [screenshot["sha256"] for screenshot in plugin["screenshots"]] == [_sha256(JPEG)]
    # The folder already held the image under its hash, so nothing was copied.
    assert capsys.readouterr().out.splitlines()[0] == "updated the listing of weather (index sequence 4)"


def test_listing_rewrites_an_image_file_that_holds_other_bytes_under_its_hash(listed, market_key, images, capsys):
    path = listed / "packages" / "weather" / "media" / f"{_sha256(PNG)}.png"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"tampered")

    assert _listing(listed, market_key[0], "--screenshot", str(images["forecast.png"])) == 0

    assert path.read_bytes() == PNG
    capsys.readouterr()
    assert main(["market", "check", str(listed)]) == 0


def test_listing_clears_the_fields_it_is_told_to(listed, market_key, images):
    _listing(listed, market_key[0], "--homepage", "https://weather.example", "--icon", str(images["icon.svg"]))

    assert _listing(listed, market_key[0], "--clear", "homepage", "--clear", "icon") == 0

    plugin = _index(listed)["plugins"][0]
    assert "homepage" not in plugin and "icon" not in plugin


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (["--icon", "{images}/forecast.html"], "is not an allowed icon format (.png, .svg)"),
        (["--icon", "{images}/fake.png"], "is not a PNG image"),
        (["--icon", "{images}/scripted.svg"], "contains a <script> element"),
        (["--screenshot", "{images}/icon.svg"], "is not an allowed screenshot format (.png, .jpg, .jpeg, .webp)"),
        (["--screenshot", "{images}/big.png"], "is larger than 1048576 bytes, the cap on a screenshot"),
        (["--screenshot", "{images}/missing.png"], "is missing or not a regular file"),
        (["--screenshot", "{images}/forecast.png", "one", "two"], "--screenshot takes a file and at most one caption"),
        (["--homepage", "https://weather.example", "--clear", "homepage"], "homepage is both given and cleared"),
    ],
    ids=["html icon", "html named .png", "scripted svg", "svg screenshot", "screenshot over 1 MiB", "missing file", "two captions", "given and cleared"],
)
def test_a_listing_refused_before_publishing_is_a_usage_error_and_writes_nothing(
    listed, market_key, images, options, message, capsys
):
    folder = images["icon.svg"].parent
    (folder / "forecast.html").write_bytes(b"<!doctype html>")
    (folder / "fake.png").write_bytes(b"<!doctype html>")
    (folder / "scripted.svg").write_bytes(b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>')
    (folder / "big.png").write_bytes(PNG + b"\x00" * (1024 * 1024))
    before = _snapshot(listed)

    assert _listing(listed, market_key[0], *[option.format(images=folder) for option in options]) == 2

    assert message in capsys.readouterr().err
    assert _snapshot(listed) == before


@pytest.mark.parametrize(
    ("options", "loc"),
    [
        (["--category", "Not A Slug"], "index.plugins[0].categories[0]"),
        (["--homepage", "http://weather.example"], "index.plugins[0].homepage"),
        (["--screenshot", "{images}/forecast.png", "two\nlines"], "index.plugins[0].screenshots[0].caption"),
    ],
    ids=["category", "plain http homepage", "caption of two lines"],
)
def test_a_listing_the_index_refuses_writes_nothing_not_even_its_images(listed, market_key, images, options, loc, capsys):
    before = _snapshot(listed)

    exit_code = _listing(listed, market_key[0], *[option.format(images=images["icon.svg"].parent) for option in options])

    assert exit_code == 1
    assert capsys.readouterr().out.startswith(f"{loc}: ")
    assert _snapshot(listed) == before


def test_listing_a_plugin_the_market_does_not_list_is_a_usage_error(market, market_key, capsys):
    before = _snapshot(market)

    assert _listing(market, market_key[0], "--homepage", "https://weather.example") == 2

    assert "weather is not listed in this market; publish a version with market add first" in capsys.readouterr().err
    assert _snapshot(market) == before


def _pack_described(plugin_source, tmp_path, version, description):
    source, _ = plugin_source
    manifest = json.loads((source / "manifest.json").read_text())
    manifest["description"] = description
    (source / "manifest.json").write_text(json.dumps(manifest))
    return _pack(plugin_source, tmp_path, version=version)


def test_the_first_add_takes_the_description_from_the_manifest(listed):
    assert _index(listed)["plugins"][0]["description"] == "Forecasts for the places your organization cares about."


def test_a_newer_version_refreshes_a_description_that_came_from_the_manifest(plugin_source, listed, market_key, tmp_path):
    newer = _pack_described(plugin_source, tmp_path, "0.2.0", "Forecasts and rain radar.")

    assert _add(listed, newer, market_key[0]) == 0

    assert _index(listed)["plugins"][0]["description"] == "Forecasts and rain radar."


def test_a_newer_version_keeps_the_markdown_description_a_listing_set(plugin_source, listed, market_key, tmp_path):
    description = tmp_path / "DESCRIPTION.md"
    description.write_text("Forecasts, **in Markdown**.\n")
    _listing(listed, market_key[0], "--description", str(description))
    newer = _pack_described(plugin_source, tmp_path, "0.2.0", "Forecasts and rain radar.")

    assert _add(listed, newer, market_key[0]) == 0

    plugin = _index(listed)["plugins"][0]
    assert plugin["description"] == "Forecasts, **in Markdown**.\n"
    assert plugin["versions"][0]["version"] == "0.2.0"


def test_an_older_version_leaves_the_description_as_it_is(plugin_source, market, market_key, tmp_path, capsys):
    _add(market, _pack_described(plugin_source, tmp_path, "0.2.0", "Forecasts and rain radar."), market_key[0])

    assert _add(market, _pack_described(plugin_source, tmp_path, "0.1.0", "Old forecasts."), market_key[0]) == 0

    assert _index(market)["plugins"][0]["description"] == "Forecasts and rain radar."


@pytest.mark.parametrize(
    ("damage", "problem"),
    [
        (lambda path: path.unlink(), "is missing or not a regular file"),
        (lambda path: path.write_bytes(path.read_bytes() + b"\x00"), f"is {len(PNG) + 1} bytes, but the index lists {len(PNG)}"),
        (lambda path: path.write_bytes(b"\x00" + path.read_bytes()[1:]), "does not match the sha256 the index lists"),
    ],
    ids=["missing", "grown", "tampered"],
)
def test_check_reports_an_image_that_does_not_match_the_index(listed, market_key, images, damage, problem, capsys):
    _listing(listed, market_key[0], "--screenshot", str(images["forecast.png"]))
    path = f"packages/weather/media/{_sha256(PNG)}.png"
    damage(listed / path)
    capsys.readouterr()

    assert main(["market", "check", str(listed)]) == 1

    assert capsys.readouterr().out.splitlines() == ["invalid", f"{path}: {problem}"]


@pytest.mark.parametrize(
    ("scripted", "problem"),
    [
        (b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>', "has an event handler attribute (onload)"),
        (
            b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:h="http://www.w3.org/1999/xhtml"><rect/>'
            b'<h:iframe srcdoc="&lt;script&gt;parent.document.title=1&lt;/script&gt;"/></svg>',
            "contains an element outside the SVG namespace (<iframe>)",
        ),
    ],
    ids=["event handler", "XHTML iframe with srcdoc"],
)
def test_check_reports_an_image_that_breaks_a_format_rule_even_when_the_index_lists_its_hash(listed, market_key, scripted, problem, capsys):
    # Written by hand or by another tool: the hash matches, so only the format rule can tell.
    path = f"packages/weather/media/{_sha256(scripted)}.svg"
    (listed / "packages" / "weather" / "media").mkdir()
    (listed / path).write_bytes(scripted)
    index = _index(listed)
    index["plugins"][0]["icon"] = {"path": path, "sha256": _sha256(scripted), "size": len(scripted)}
    index["sequence"] += 1
    raw = (json.dumps(index, indent=2) + "\n").encode("utf-8")
    (listed / "index.json").write_bytes(raw)
    secret_key = SecretKey.from_file_text(market_key[0].read_text())
    (listed / "index.json.minisig").write_text(sign_market_file("index", raw, secret_key))
    capsys.readouterr()

    assert main(["market", "check", str(listed)]) == 1

    assert capsys.readouterr().out.splitlines() == ["invalid", f"{path}: {problem}"]


def test_check_refuses_an_image_reference_epicstaff_would_drop(listed, market_key, capsys):
    # Signed by hand as a newer tool would: EpicStaff lists the plugin without the screenshot,
    # but a market checks what it publishes against its own SDK.
    index = _index(listed)
    index["plugins"][0]["screenshots"] = [{"path": "packages/weather/media/shot.avif", "sha256": "c" * 64, "size": 10}]
    index["sequence"] += 1
    raw = (json.dumps(index, indent=2) + "\n").encode("utf-8")
    secret_key = SecretKey.from_file_text(market_key[0].read_text())
    signature = sign(raw, secret_key, trusted_comment=index_trusted_comment(index["sequence"], raw), untrusted_comment="newer sdk")
    (listed / "index.json").write_bytes(raw)
    (listed / "index.json.minisig").write_text(signature)
    capsys.readouterr()

    assert main(["market", "check", str(listed)]) == 1

    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "invalid"
    assert [line.split(": ")[0] for line in lines[1:]] == ["index.plugins[0].screenshots[0]"]


DECLARED_COMMIT = "89abcdef0123456789abcdef0123456789abcdef"


@pytest.mark.parametrize(
    ("options", "build", "source"),
    [
        ([], None, None),
        (
            ["--repository", "https://github.com/acme/weather", "--commit", COMMIT, "--built-by", "market"],
            {"by": "market"},
            {"repository": "https://github.com/acme/weather", "commit": COMMIT},
        ),
        (["--built-by", "developer"], {"by": "developer"}, None),
        (
            [
                "--built-by",
                "developer",
                "--declared-repository",
                "https://github.com/acme/weather",
                "--declared-commit",
                DECLARED_COMMIT,
            ],
            {
                "by": "developer",
                "declared_source": {"repository": "https://github.com/acme/weather", "commit": DECLARED_COMMIT},
            },
            None,
        ),
    ],
    ids=["not stated", "market from source", "developer", "developer with a declared source"],
)
def test_add_states_who_built_the_package_and_check_and_the_schema_accept_it(
    market, package, market_key, options, build, source, capsys
):
    assert _add(market, package, market_key[0], *options) == 0

    version = _index(market)["plugins"][0]["versions"][0]
    assert version.get("build") == build
    assert version.get("source") == source
    schema = json.loads((SCHEMA_DIRECTORY / "index.schema.json").read_text())
    jsonschema.Draft202012Validator(schema).validate(_index(market))
    capsys.readouterr()
    assert main(["market", "check", str(market)]) == 0
    assert capsys.readouterr().out.startswith("valid: ")


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (
            ["--repository", "https://github.com/acme/weather", "--commit", COMMIT, "--built-by", "developer"],
            "a package the developer built has no source commit",
        ),
        (
            ["--declared-repository", "https://github.com/acme/weather", "--declared-commit", DECLARED_COMMIT],
            "a declared source needs the developer as the builder",
        ),
        (
            [
                "--built-by",
                "market",
                "--declared-repository",
                "https://github.com/acme/weather",
                "--declared-commit",
                DECLARED_COMMIT,
            ],
            "a declared source needs the developer as the builder",
        ),
        (
            ["--built-by", "developer", "--declared-repository", "https://github.com/acme/weather"],
            "a declared source needs both its repository and its commit",
        ),
        (
            ["--built-by", "developer", "--declared-commit", DECLARED_COMMIT],
            "a declared source needs both its repository and its commit",
        ),
        (["--built-by", "market"], "a package the market built names the commit it was built from"),
        (
            ["--repository", "https://github.com/acme/weather", "--built-by", "market"],
            "a package the market built names the commit it was built from",
        ),
    ],
    ids=[
        "developer with a commit",
        "declared without a builder",
        "declared on a market build",
        "declared repository alone",
        "declared commit alone",
        "market without a commit",
        "market with a repository but no commit",
    ],
)
def test_build_options_that_do_not_go_together_are_usage_errors_and_write_nothing(
    market, package, market_key, options, message, capsys
):
    before = _snapshot(market)

    assert _add(market, package, market_key[0], *options) == 2

    assert message in capsys.readouterr().err
    assert _snapshot(market) == before


def test_a_declared_source_the_index_refuses_is_reported_and_writes_nothing(market, package, market_key, capsys):
    options = ["--built-by", "developer", "--declared-repository", "http://github.com/acme/weather"]
    options += ["--declared-commit", DECLARED_COMMIT]
    before = _snapshot(market)

    assert _add(market, package, market_key[0], *options) == 1

    assert capsys.readouterr().out.startswith("index.plugins[0].versions[0].build.declared_source.repository: ")
    assert _snapshot(market) == before


def test_a_builder_other_than_market_or_developer_is_refused_by_the_parser(market, package, market_key, capsys):
    with pytest.raises(SystemExit) as exited:
        _add(market, package, market_key[0], "--built-by", "ci")

    assert exited.value.code == 2


# --json


def test_check_json_of_a_tampered_market_is_market_invalid_with_each_problem(market, package, market_key, capsys):
    _add(market, package, market_key[0])
    path = market / "index.json"
    data = bytearray(path.read_bytes())
    data[data.index(b"Acme")] ^= 0x01
    path.write_bytes(bytes(data))
    capsys.readouterr()

    assert main(["market", "check", str(market), "--json"]) == 1

    document = json.loads(capsys.readouterr().out)
    assert (document["error"]["code"], document["exit_code"]) == ("market_invalid", 1)
    assert "index.json.minisig" in [problem["loc"] for problem in document["error"]["details"]["problems"]]
