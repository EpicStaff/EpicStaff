"""`market_folder.revoke` and `epicstaff-store market revoke`: a revocation is appended to
`revocations.json`, both lists are republished as a pair EpicStaff accepts (revocations first,
then the index naming them), and every refusal leaves the folder byte for byte as it was."""

import json
import os
import shutil
from datetime import datetime, timedelta

import pytest

from plugin_fixtures import ICON_SVG, SAMPLE_MANIFEST
from epicstaff_store.cli.main import main
from epicstaff_plugin.market_folder import MarketFolderError, RevocationRequest, check, revoke
from epicstaff_plugin.market_signing import read_market_file, sign_market_file
from epicstaff_plugin.signing import PublicKey, SecretKey

REASON = "Sends forecasts to an unlisted host."
UNLISTED_NOTE = "is not listed in the index; revoked all the same, for the deployments that installed it before it was removed"


def _pack(workspace, version):
    source, spa = workspace / f"weather-{version}", workspace / "dist"
    source.mkdir()
    (source / "manifest.json").write_text(json.dumps({**SAMPLE_MANIFEST, "version": version}))
    (source / "icon.svg").write_bytes(ICON_SVG)
    if not spa.exists():
        (spa / "assets").mkdir(parents=True)
        (spa / "index.html").write_text("<!doctype html><title>Weather</title><script src=app.js></script>")
        (spa / "assets" / "app.js").write_text("console.log('weather');\n")
    package = workspace / f"weather-{version}.esplugin"
    assert main(["pack", str(source), "--spa-dir", str(spa), "--out", str(package)]) == 0
    return package


@pytest.fixture(scope="module")
def published_market(tmp_path_factory):
    """A market listing weather 0.1.0 and 0.2.0 (stable) and 0.3.0 (beta), index sequence 4, built
    once; each test works on its own copy."""
    workspace = tmp_path_factory.mktemp("published")
    key_prefix = workspace / "market"
    assert main(["keygen", "--out", str(key_prefix)]) == 0
    folder = workspace / "market-folder"
    assert main(["market", "init", str(folder), "--key", str(key_prefix.with_suffix(".key")), "--name", "Acme market"]) == 0
    for version, channel in (("0.1.0", "stable"), ("0.2.0", "stable"), ("0.3.0", "beta")):
        package = _pack(workspace, version)
        assert main(["market", "add", str(folder), str(package), "--key", str(key_prefix.with_suffix(".key")), "--channel", channel]) == 0
    return folder, key_prefix.with_suffix(".key"), PublicKey.from_text(key_prefix.with_suffix(".pub").read_text())


@pytest.fixture
def market(published_market, tmp_path, capsys):
    folder, _, _ = published_market
    copy = tmp_path / "market"
    shutil.copytree(folder, copy)
    capsys.readouterr()
    return copy


@pytest.fixture
def key_path(published_market):
    return published_market[1]


@pytest.fixture
def public_key(published_market):
    return published_market[2]


@pytest.fixture
def secret_key(key_path):
    return SecretKey.from_file_text(key_path.read_text())


def _document(market, kind):
    return json.loads((market / f"{kind}.json").read_text())


def _snapshot(folder):
    return {str(path.relative_to(folder)): path.read_bytes() if path.is_file() else None for path in folder.rglob("*")}


def _publish_revocations(market, secret_key, change):
    """Sign `revocations.json` after `change` edits its document, leaving the index as it is."""
    document = _document(market, "revocations")
    change(document)
    raw = (json.dumps(document, indent=2) + "\n").encode("utf-8")
    (market / "revocations.json").write_bytes(raw)
    (market / "revocations.json.minisig").write_text(sign_market_file("revocations", raw, secret_key))


def _revoke_command(market, key_path, plugin_id, *options):
    return main(["market", "revoke", str(market), plugin_id, "--key", str(key_path), *options])


def _timestamp(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def test_revoke_appends_the_entry_and_republishes_both_lists_as_a_pair_epicstaff_accepts(market, secret_key, public_key):
    _publish_revocations(market, secret_key, lambda document: document.update(generated_at="2020-01-01T00:00:00Z"))
    index_before = _document(market, "index")

    published = revoke(market, "weather", secret_key, RevocationRequest(REASON, ("0.1.0",), replacement_version="0.2.0"))

    revocations, index = _document(market, "revocations"), _document(market, "index")
    assert revocations["sequence"] == 2
    assert revocations["revocations"] == [
        {
            "plugin_id": "weather",
            "versions": ["0.1.0"],
            "reason": REASON,
            "revoked_at": revocations["generated_at"],
            "replacement_version": "0.2.0",
        }
    ]
    assert index["sequence"] == index_before["sequence"] + 1 == 5
    assert index["revocations_sequence"] == 2
    assert index["generated_at"] == revocations["generated_at"] != "2020-01-01T00:00:00Z"
    assert _timestamp(index["generated_at"]) >= _timestamp(index_before["generated_at"])
    assert _timestamp(index["expires_at"]) - _timestamp(index["generated_at"]) == timedelta(days=30)
    assert index["plugins"] == index_before["plugins"]
    assert (published.plugin_id, published.versions, published.all_versions) == ("weather", ("0.1.0",), False)
    assert (published.revocations_sequence, published.index_sequence, published.notes) == (2, 5, ())


def test_the_republished_folder_passes_the_check_with_the_pinned_key(market, secret_key, public_key):
    revoke(market, "weather", secret_key, RevocationRequest(REASON, ("0.1.0",)))

    result = check(market, public_key)

    assert result.problems == ()
    assert result.revocations.sequence == result.index.revocations_sequence == 2
    for kind in ("index", "revocations"):
        verified = read_market_file(
            kind, (market / f"{kind}.json").read_bytes(), (market / f"{kind}.json.minisig").read_bytes(), [public_key]
        )
        assert verified.signed_by == public_key


def test_revoking_every_version_lists_the_star_without_a_replacement(market, secret_key):
    published = revoke(market, "weather", secret_key, RevocationRequest(REASON, all_versions=True))

    entry = _document(market, "revocations")["revocations"][0]
    assert entry["versions"] == "*"
    assert "replacement_version" not in entry
    assert (published.versions, published.all_versions) == ((), True)


def test_revoking_every_version_is_allowed_when_some_are_already_revoked(market, secret_key):
    revoke(market, "weather", secret_key, RevocationRequest("First reason.", ("0.1.0",)))

    revoke(market, "weather", secret_key, RevocationRequest(REASON, all_versions=True))

    assert [entry["versions"] for entry in _document(market, "revocations")["revocations"]] == [["0.1.0"], "*"]


def test_a_replacement_older_than_the_revoked_version_is_allowed(market, secret_key):
    # EpicStaff tells the Superadmin it does not downgrade; the market may still recommend it.
    revoke(market, "weather", secret_key, RevocationRequest(REASON, ("0.2.0",), replacement_version="0.1.0"))

    assert _document(market, "revocations")["revocations"][0]["replacement_version"] == "0.1.0"


def test_a_list_newer_than_the_index_names_is_raised_by_one_and_named_by_the_new_index(market, secret_key, public_key):
    _publish_revocations(market, secret_key, lambda document: document.update(sequence=4))

    published = revoke(market, "weather", secret_key, RevocationRequest(REASON, ("0.1.0",)))

    assert published.revocations_sequence == _document(market, "revocations")["sequence"] == 5
    assert _document(market, "index")["revocations_sequence"] == 5
    assert check(market, public_key).ok


def test_fields_this_sdk_does_not_know_survive_the_republication(market, secret_key):
    _publish_revocations(market, secret_key, lambda document: document.update({"x-mirror": "kept"}))

    revoke(market, "weather", secret_key, RevocationRequest(REASON, ("0.1.0",)))

    assert _document(market, "revocations")["x-mirror"] == "kept"


def test_revocations_json_is_on_disk_before_the_index_that_names_it(market, secret_key, public_key, monkeypatch):
    seen_with_the_index = {}
    original_replace = os.replace

    def replace_recording(source, target):
        name = os.path.basename(target)
        if name in ("index.json", "index.json.minisig"):
            seen_with_the_index[name] = _document(market, "revocations")["sequence"]
        if name == "index.json.minisig":
            # The last file: the pair a reader sees from now on must already verify.
            read_market_file(
                "revocations",
                (market / "revocations.json").read_bytes(),
                (market / "revocations.json.minisig").read_bytes(),
                [public_key],
            )
        original_replace(source, target)

    monkeypatch.setattr(os, "replace", replace_recording)

    revoke(market, "weather", secret_key, RevocationRequest(REASON, ("0.1.0",)))

    assert seen_with_the_index == {"index.json": 2, "index.json.minisig": 2}


@pytest.mark.parametrize(
    ("plugin_id", "versions", "expected_notes"),
    [
        ("weather", ("0.1.0", "0.3.0"), ()),
        ("weather", ("0.1.0", "0.0.9"), (f"weather 0.0.9 {UNLISTED_NOTE}",)),
        ("radar", ("1.0.0", "1.1.0"), (f"radar {UNLISTED_NOTE}",)),
    ],
    ids=["listed versions", "an unlisted version", "an unlisted plugin"],
)
def test_a_plugin_or_version_the_index_does_not_list_is_revoked_with_a_note(
    market, secret_key, plugin_id, versions, expected_notes
):
    published = revoke(market, plugin_id, secret_key, RevocationRequest(REASON, versions))

    assert published.notes == expected_notes
    assert _document(market, "revocations")["revocations"][0]["versions"] == list(versions)


def test_a_reason_of_200_characters_is_published(market, secret_key):
    revoke(market, "weather", secret_key, RevocationRequest("r" * 200, ("0.1.0",)))

    assert _document(market, "revocations")["revocations"][0]["reason"] == "r" * 200


@pytest.mark.parametrize(
    "request_",
    [RevocationRequest(REASON), RevocationRequest(REASON, ("0.1.0",), all_versions=True)],
    ids=["neither", "both"],
)
def test_the_api_refuses_neither_or_both_versions_and_all_versions(market, secret_key, request_):
    before = _snapshot(market)

    with pytest.raises(MarketFolderError, match="name the versions to revoke, or all versions, but not both"):
        revoke(market, "weather", secret_key, request_)

    assert _snapshot(market) == before


def test_cli_revokes_and_prints_the_versions_both_sequences_and_the_key(market, key_path, public_key, capsys):
    exit_code = _revoke_command(
        market, key_path, "weather", "--version", "0.1.0", "--version", "0.3.0",
        "--reason", REASON, "--replacement", "0.2.0", "--valid-for-days", "7",
    )  # fmt: skip

    assert exit_code == 0
    assert capsys.readouterr().out.splitlines() == [
        "revoked weather 0.1.0, 0.3.0 (revocations sequence 2, index sequence 5)",
        f"key id: {public_key.display_id}",
        f"fingerprint: {public_key.fingerprint}",
    ]
    entry = _document(market, "revocations")["revocations"][0]
    assert (entry["versions"], entry["replacement_version"]) == (["0.1.0", "0.3.0"], "0.2.0")
    index = _document(market, "index")
    assert _timestamp(index["expires_at"]) - _timestamp(index["generated_at"]) == timedelta(days=7)
    assert main(["market", "check", str(market), "--public-key", public_key.to_text()]) == 0


def test_cli_revokes_every_version_of_an_unlisted_plugin_and_prints_the_note(market, key_path, capsys):
    exit_code = _revoke_command(market, key_path, "radar", "--all-versions", "--reason", REASON)

    assert exit_code == 0
    assert capsys.readouterr().out.splitlines()[:2] == [
        "revoked every version of radar (revocations sequence 2, index sequence 5)",
        f"note: radar {UNLISTED_NOTE}",
    ]


@pytest.fixture
def market_with_revocations(market, secret_key, capsys):
    """The market after weather 0.1.0 and every version of radar were revoked."""
    revoke(market, "weather", secret_key, RevocationRequest("First reason.", ("0.1.0",)))
    revoke(market, "radar", secret_key, RevocationRequest("Withdrawn.", all_versions=True))
    capsys.readouterr()
    return market


@pytest.mark.parametrize(
    ("plugin_id", "options", "message"),
    [
        ("weather", ["--version", "0.2.0", "--version", "0.2.0"], "0.2.0 is given twice (build metadata aside)"),
        ("weather", ["--version", "0.2.0", "--version", "0.2.0+rebuilt"], "0.2.0+rebuilt is given twice (build metadata aside)"),
        ("weather", ["--version", "0.2.0", "--version", "0.1.0"], "weather 0.1.0 is already revoked"),
        ("weather", ["--version", "0.1.0+rebuilt"], "weather 0.1.0+rebuilt is already revoked"),
        ("radar", ["--version", "1.0.0"], "every version of radar is already revoked"),
        ("radar", ["--all-versions"], "every version of radar is already revoked"),
        ("weather", ["--all-versions", "--replacement", "0.2.0"], "a replacement cannot go with all versions"),
        ("weather", ["--version", "0.2.0", "--replacement", "0.9.0"], "the replacement 0.9.0 is not a stable version of weather this market lists"),
        ("weather", ["--version", "0.2.0", "--replacement", "0.3.0"], "the replacement 0.3.0 is not a stable version of weather this market lists"),
        ("storm", ["--version", "2.0.0", "--replacement", "1.0.0"], "the replacement 1.0.0 is not a stable version of storm this market lists"),
        ("weather", ["--version", "0.2.0", "--replacement", "0.1.0"], "the replacement 0.1.0 is revoked"),
        ("weather", ["--version", "0.2.0", "--replacement", "0.2.0+rebuilt"], "the replacement 0.2.0+rebuilt is revoked"),
        ("weather", ["--version", "0.2.0", "--valid-for-days", "366"], "--valid-for-days: must be a whole number from 1 to 365"),
        ("weather", ["--reason", REASON], "one of the arguments --version --all-versions is required"),
        ("weather", ["--version", "0.2.0", "--all-versions"], "argument --all-versions: not allowed with argument --version"),
    ],
    ids=[
        "a version twice",
        "a version twice with build metadata",
        "an already revoked version",
        "an already revoked version with build metadata",
        "a version when every version is revoked",
        "every version again",
        "a replacement with every version",
        "an unlisted replacement",
        "a beta replacement",
        "a replacement of an unlisted plugin",
        "a revoked replacement",
        "a replacement this request revokes",
        "valid-for-days out of range",
        "neither versions nor all versions",
        "both versions and all versions",
    ],
)
def test_a_refused_revocation_is_a_usage_error_and_writes_nothing(market_with_revocations, key_path, plugin_id, options, message, capsys):
    if "--reason" not in options:
        options = [*options, "--reason", REASON]
    before = _snapshot(market_with_revocations)

    try:
        exit_code = _revoke_command(market_with_revocations, key_path, plugin_id, *options)
    except SystemExit as exited:  # argparse refuses before the command runs
        exit_code = exited.code

    assert exit_code == 2
    assert message in capsys.readouterr().err
    assert _snapshot(market_with_revocations) == before


@pytest.mark.parametrize(
    ("options", "problem"),
    [
        (["--version", "0.2.0", "--reason", "r" * 201], "revocations.revocations[2].reason: String should have at most 200 characters"),
        (["--version", "0.2.0", "--reason", ""], "revocations.revocations[2].reason: String should have at least 1 character"),
        (["--version", "0.2.0", "--reason", "Bad\x07reason"], "revocations.revocations[2].reason: must not contain control characters"),
        (["--version", "two", "--reason", REASON], "revocations.revocations[2].versions.list[constrained-str][0]: String should match pattern"),
    ],
    ids=["a reason over 200 characters", "an empty reason", "a control character in the reason", "a version that is not SemVer"],
)
def test_an_entry_that_breaks_a_protocol_rule_is_invalid_and_writes_nothing(market_with_revocations, key_path, options, problem, capsys):
    before = _snapshot(market_with_revocations)

    assert _revoke_command(market_with_revocations, key_path, "weather", *options) == 1

    assert problem in capsys.readouterr().out
    assert _snapshot(market_with_revocations) == before


def test_a_key_that_is_not_the_market_s_writes_nothing(market, tmp_path, capsys):
    assert main(["keygen", "--out", str(tmp_path / "other")]) == 0
    before = _snapshot(market)
    capsys.readouterr()

    assert _revoke_command(market, tmp_path / "other.key", "weather", "--version", "0.1.0", "--reason", REASON) == 2

    assert "is not an active signing key of this market" in capsys.readouterr().err
    assert _snapshot(market) == before


def test_a_folder_holding_revocations_older_than_its_index_names_is_refused_and_left_as_it_is(market, secret_key, key_path, capsys):
    old_revocations = {name: (market / name).read_bytes() for name in ("revocations.json", "revocations.json.minisig")}
    revoke(market, "weather", secret_key, RevocationRequest("First reason.", ("0.1.0",)))
    for name, data in old_revocations.items():
        (market / name).write_bytes(data)
    before = _snapshot(market)
    capsys.readouterr()

    assert _revoke_command(market, key_path, "weather", "--version", "0.2.0", "--reason", REASON) == 2

    assert "index.json names revocations sequence 2, but revocations.json is sequence 1" in capsys.readouterr().err
    assert _snapshot(market) == before
