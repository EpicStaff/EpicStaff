"""Rotating a market's key: `market_folder.rotate_key` announces the new key in a market.json the
old key signs, the old key alone publishes during the overlap, and `finish_rotation` re-signs every
package and file with the new key and drops the old one. Each refusal leaves the folder byte for
byte as it was, and a finish that fails part-way completes when run again."""

import hashlib
import json
import os
import shutil
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from plugin_fixtures import ICON_SVG, SAMPLE_MANIFEST
from epicstaff_store.cli.main import main
from epicstaff_plugin.contracts.market import MAX_SIGNING_KEYS
from epicstaff_plugin.market_folder import (
    FinishedRotation,
    KeyRotation,
    ListingDetails,
    MarketFolderError,
    RevocationRequest,
    add_package,
    check,
    finish_rotation,
    revoke,
    rotate_key,
    set_access,
    set_listing,
)
from epicstaff_plugin.market_signing import MarketFileError, read_market_file, sign_market_file
from epicstaff_plugin.package_layout import read_package_file
from epicstaff_plugin.package_writer import write_signed_copy
from epicstaff_plugin.signing import (
    SecretKey,
    TrustedKey,
    evaluate_package_signature,
    generate_secret_key,
    sign_package,
)

# In the index's order, newest first: the order finish_rotation re-signs them in.
PACKAGES = ("packages/weather/0.3.0.esplugin", "packages/weather/0.2.0.esplugin", "packages/weather/0.1.0.esplugin")
NEW_KEY = generate_secret_key()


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
    """A market listing weather 0.1.0, 0.2.0 and 0.3.0, index sequence 4, a fourth package (0.4.0)
    not yet published, and another build of 0.1.0 with a different page; built once, each test
    works on its own copy."""
    workspace = tmp_path_factory.mktemp("published")
    key_prefix = workspace / "market"
    assert main(["keygen", "--out", str(key_prefix)]) == 0
    (workspace / "new.key").write_text(NEW_KEY.to_file_text())
    folder = workspace / "market-folder"
    key_path = key_prefix.with_suffix(".key")
    assert main(["market", "init", str(folder), "--key", str(key_path), "--name", "Acme market"]) == 0
    for version in ("0.1.0", "0.2.0", "0.3.0"):
        assert main(["market", "add", str(folder), str(_pack(workspace, version)), "--key", str(key_path)]) == 0
    rebuild = workspace / "rebuild"
    (rebuild / "dist" / "assets").mkdir(parents=True)
    (rebuild / "dist" / "index.html").write_text("<!doctype html><title>Weather</title><script src=app.js></script>")
    (rebuild / "dist" / "assets" / "app.js").write_text("console.log('another weather');\n")
    return folder, key_path, workspace / "new.key", _pack(workspace, "0.4.0"), _pack(rebuild, "0.1.0")


@pytest.fixture
def market(published_market, tmp_path, capsys):
    copy = tmp_path / "market"
    shutil.copytree(published_market[0], copy)
    capsys.readouterr()
    return copy


@pytest.fixture
def old_key_path(published_market):
    return published_market[1]


@pytest.fixture
def new_key_path(published_market):
    return published_market[2]


@pytest.fixture
def unpublished_package(published_market):
    return published_market[3]


@pytest.fixture
def rebuilt_package(published_market):
    return published_market[4]


@pytest.fixture
def old_key(old_key_path):
    return SecretKey.from_file_text(old_key_path.read_text())


@pytest.fixture
def rotating_market(market, old_key):
    rotate_key(market, old_key, NEW_KEY.public_key)
    return market


def _document(market, kind):
    return json.loads((market / f"{kind}.json").read_text())


def _read(market, kind, keys):
    return read_market_file(
        kind, (market / f"{kind}.json").read_bytes(), (market / f"{kind}.json.minisig").read_bytes(), keys
    )


def _timestamp(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _snapshot(folder):
    return {str(path.relative_to(folder)): path.read_bytes() if path.is_file() else None for path in folder.rglob("*")}


def _listed(*entries):
    return [{"key_id": key.public_key.display_id, "public_key": key.public_key.to_text(), "status": status} for key, status in entries]


def _write_market(market, document, signer):
    raw = (json.dumps(document, indent=2) + "\n").encode("utf-8")
    (market / "market.json").write_bytes(raw)
    (market / "market.json.minisig").write_text(sign_market_file("market", raw, signer))


def _package_signed_with(market, path, key):
    archive = read_package_file(market / path)
    verdict = evaluate_package_signature(
        archive.contents,
        archive.manifest.id,
        archive.manifest.version,
        archive.signature,
        [TrustedKey(name="market", public_key=key.public_key)],
    )
    return verdict.trust == "trusted"


# Announcing


def test_rotate_key_lists_the_old_key_retiring_and_the_new_one_active_signed_by_the_old_key(market, old_key):
    before = _snapshot(market)

    rotation = rotate_key(market, old_key, NEW_KEY.public_key)

    assert rotation == KeyRotation(retiring=old_key.public_key, new=NEW_KEY.public_key)
    assert _document(market, "market")["signing_keys"] == _listed((old_key, "retiring"), (NEW_KEY, "active"))
    # A deployment that pinned only the old key reads the announcement.
    assert _read(market, "market", [old_key.public_key]).signed_by == old_key.public_key
    after = _snapshot(market)
    assert {name for name in before if before[name] != after[name]} == {"market.json", "market.json.minisig"}


def test_a_market_mid_rotation_passes_the_check_and_reports_the_rotation(rotating_market, old_key):
    for public_key in (None, old_key.public_key):
        result = check(rotating_market, public_key)

        assert result.problems == ()
        assert result.retiring_keys == (old_key.public_key,)
        assert result.notes == ()


def test_the_check_notes_an_index_signed_by_the_new_key_during_the_rotation(rotating_market, old_key):
    raw = (rotating_market / "index.json").read_bytes()
    (rotating_market / "index.json.minisig").write_text(sign_market_file("index", raw, NEW_KEY))

    result = check(rotating_market)

    assert result.problems == ()
    assert result.notes == (
        f"index.json is signed with key {NEW_KEY.public_key.display_id} while the market rotates from key "
        f"{old_key.public_key.display_id}: an EpicStaff that has not confirmed key "
        f"{NEW_KEY.public_key.display_id} refuses the market until it does",
    )


def test_a_market_without_a_rotation_reports_no_retiring_key(market):
    result = check(market)

    assert result.problems == ()
    assert result.retiring_keys == ()


def _already_rotating(market, old_key):
    rotate_key(market, old_key, NEW_KEY.public_key)
    return old_key, generate_secret_key().public_key, "the market is already rotating its key"


def _not_an_active_key(market, old_key):
    return generate_secret_key(), NEW_KEY.public_key, "is not an active signing key of this market"


def _already_listed(market, old_key):
    return old_key, old_key.public_key, "is already listed in market.json"


def _the_most_keys(market, old_key):
    others = [generate_secret_key() for _ in range(MAX_SIGNING_KEYS - 1)]
    document = _document(market, "market")
    document["signing_keys"] = _listed((old_key, "active"), *((other, "active") for other in others))
    _write_market(market, document, old_key)
    return old_key, NEW_KEY.public_key, f"already lists {MAX_SIGNING_KEYS} keys"


@pytest.mark.parametrize(
    "arrange",
    [_already_rotating, _not_an_active_key, _already_listed, _the_most_keys],
    ids=["already rotating", "key not active", "new key already listed", "8 keys already listed"],
)
def test_a_refused_rotation_leaves_the_folder_as_it_was(market, old_key, arrange):
    secret_key, new_public_key, message = arrange(market, old_key)
    before = _snapshot(market)

    with pytest.raises(MarketFolderError, match=message):
        rotate_key(market, secret_key, new_public_key)

    assert _snapshot(market) == before


def test_one_key_short_of_the_cap_may_still_announce_a_new_key(market, old_key):
    others = [generate_secret_key() for _ in range(MAX_SIGNING_KEYS - 2)]
    document = _document(market, "market")
    document["signing_keys"] = _listed((old_key, "active"), *((other, "active") for other in others))
    _write_market(market, document, old_key)

    rotate_key(market, old_key, NEW_KEY.public_key)

    assert len(_document(market, "market")["signing_keys"]) == MAX_SIGNING_KEYS


# Publishing during the overlap


def test_the_retiring_key_publishes_during_the_rotation(rotating_market, old_key, unpublished_package):
    added = add_package(rotating_market, unpublished_package, old_key)

    assert _read(rotating_market, "index", [old_key.public_key]).document.sequence == added.index_sequence == 5
    assert _package_signed_with(rotating_market, added.package_path, old_key)


@pytest.mark.parametrize(
    "publish",
    [
        lambda market, key, package: add_package(market, package, key),
        lambda market, key, package: set_listing(market, "weather", key, ListingDetails(summary="Forecasts.")),
        lambda market, key, package: revoke(market, "weather", key, RevocationRequest("Leaks data.", ("0.1.0",))),
        lambda market, key, package: set_access(market, key, "token"),
    ],
    ids=["add", "listing", "revoke", "set-access"],
)
def test_the_new_key_may_not_publish_before_the_rotation_finishes(rotating_market, old_key, unpublished_package, publish):
    before = _snapshot(rotating_market)

    with pytest.raises(MarketFolderError) as refused:
        publish(rotating_market, NEW_KEY, unpublished_package)

    assert str(refused.value) == (
        f"the market is rotating to key {NEW_KEY.public_key.display_id}; it signs once market finish-rotation "
        f"has run. Publish with the retiring key {old_key.public_key.display_id} until then"
    )
    assert _snapshot(rotating_market) == before


def test_a_key_the_market_does_not_list_may_not_publish_during_the_rotation(rotating_market, old_key, unpublished_package):
    before = _snapshot(rotating_market)

    with pytest.raises(MarketFolderError, match=f"publish with the retiring key {old_key.public_key.display_id}"):
        add_package(rotating_market, unpublished_package, generate_secret_key())

    assert _snapshot(rotating_market) == before


# Finishing


def test_finish_re_signs_every_package_with_the_new_key_only(rotating_market, old_key):
    finished = finish_rotation(rotating_market, NEW_KEY)

    assert finished == FinishedRotation(
        new=NEW_KEY.public_key, retired=(old_key.public_key,), resigned_packages=PACKAGES, index_sequence=5
    )
    for path in PACKAGES:
        assert _package_signed_with(rotating_market, path, NEW_KEY)
        assert not _package_signed_with(rotating_market, path, old_key)


def test_finish_publishes_the_index_with_the_new_hashes_signed_by_the_new_key(rotating_market, old_key):
    finish_rotation(rotating_market, NEW_KEY)

    index = _read(rotating_market, "index", [NEW_KEY.public_key]).document
    assert index.sequence == 5
    for version in index.plugins[0].versions:
        data = (rotating_market / version.package.path).read_bytes()
        assert (version.package.sha256, version.package.size) == (hashlib.sha256(data).hexdigest(), len(data))
    with pytest.raises(MarketFileError) as refused:
        _read(rotating_market, "index", [old_key.public_key])
    assert refused.value.code == "unknown_key"


def test_finish_signs_the_revocations_again_unchanged_with_the_new_key(rotating_market, old_key):
    before = (rotating_market / "revocations.json").read_bytes()

    finish_rotation(rotating_market, NEW_KEY)

    assert (rotating_market / "revocations.json").read_bytes() == before
    assert _read(rotating_market, "revocations", [NEW_KEY.public_key]).document.sequence == 1
    assert _read(rotating_market, "index", [NEW_KEY.public_key]).document.revocations_sequence == 1


def test_finish_leaves_market_json_listing_only_the_new_key_signed_by_it(rotating_market, old_key):
    finish_rotation(rotating_market, NEW_KEY)

    assert _document(rotating_market, "market")["signing_keys"] == _listed((NEW_KEY, "active"))
    assert _read(rotating_market, "market", [old_key.public_key, NEW_KEY.public_key]).signed_by == NEW_KEY.public_key
    # A deployment that never confirmed the new key no longer reads the market.
    with pytest.raises(MarketFileError) as refused:
        _read(rotating_market, "market", [old_key.public_key])
    assert refused.value.code == "unknown_key"


def test_after_finishing_the_folder_passes_the_check_with_the_new_key_and_not_the_old_one(rotating_market, old_key):
    finish_rotation(rotating_market, NEW_KEY)

    assert check(rotating_market, NEW_KEY.public_key).problems == ()
    assert check(rotating_market, NEW_KEY.public_key).retiring_keys == ()
    assert not check(rotating_market, old_key.public_key).ok


def test_finish_writes_the_packages_first_and_market_json_after_the_index(rotating_market, monkeypatch):
    replaced = []
    original_replace = os.replace

    def replace_recording(source, target):
        replaced.append(os.path.relpath(target, rotating_market))
        original_replace(source, target)

    monkeypatch.setattr(os, "replace", replace_recording)

    finish_rotation(rotating_market, NEW_KEY)

    final = [name for name in replaced if not os.path.basename(name).startswith(".")]
    assert final[:3] == list(PACKAGES)
    assert final[3:] == [
        "revocations.json",
        "index.json",
        "market.json",
        "revocations.json.minisig",
        "index.json.minisig",
        "market.json.minisig",
    ]


def test_fields_this_sdk_does_not_know_survive_the_rotation(market, old_key):
    document = _document(market, "market")
    document["x-mirror"] = "kept"
    _write_market(market, document, old_key)

    rotate_key(market, old_key, NEW_KEY.public_key)
    finish_rotation(market, NEW_KEY)

    assert _document(market, "market")["x-mirror"] == "kept"


def _not_rotating(market, old_key):
    return market, NEW_KEY, "the market is not rotating its key"


def _the_retiring_key(market, old_key):
    rotate_key(market, old_key, NEW_KEY.public_key)
    return market, old_key, "is not the market's new key"


def _a_stranger(market, old_key):
    rotate_key(market, old_key, NEW_KEY.public_key)
    return market, generate_secret_key(), "is not the market's new key"


def _an_unreadable_package(market, old_key):
    rotate_key(market, old_key, NEW_KEY.public_key)
    (market / PACKAGES[2]).write_bytes(b"not a zip archive")
    return market, NEW_KEY, f"{PACKAGES[2]} cannot be read"


def _a_package_signed_by_an_unlisted_key(market, old_key):
    rotate_key(market, old_key, NEW_KEY.public_key)
    path = market / PACKAGES[2]
    archive = read_package_file(path)
    signature = sign_package(archive.contents, "weather", "0.1.0", generate_secret_key())
    write_signed_copy(path, archive, signature, path)
    return market, NEW_KEY, f"{PACKAGES[2]} does not carry a valid signature by a key market.json lists"


def _a_missing_package(market, old_key):
    rotate_key(market, old_key, NEW_KEY.public_key)
    (market / PACKAGES[1]).unlink()
    return market, NEW_KEY, f"{PACKAGES[1]} is missing or not a regular file"


@pytest.mark.parametrize(
    "arrange",
    [_not_rotating, _the_retiring_key, _a_stranger, _an_unreadable_package, _a_package_signed_by_an_unlisted_key, _a_missing_package],
    ids=["no rotation", "the retiring key", "a key the market does not list", "an unreadable package", "a package signed by an unlisted key", "a missing package"],
)
def test_a_refused_finish_leaves_the_folder_as_it_was(market, old_key, arrange):
    folder, secret_key, message = arrange(market, old_key)
    before = _snapshot(folder)

    with pytest.raises(MarketFolderError, match=message):
        finish_rotation(folder, secret_key)

    assert _snapshot(folder) == before


def test_finish_refuses_a_package_the_old_key_signed_that_is_not_the_file_the_index_lists(
    rotating_market, old_key, rebuilt_package
):
    """Another build of a listed version, signed with the old key and copied over the published
    file: re-signing it would make the new key vouch for bytes no deployment was offered."""
    archive = read_package_file(rebuilt_package, ignore_signature=True)
    signature = sign_package(archive.contents, "weather", "0.1.0", old_key)
    write_signed_copy(rebuilt_package, archive, signature, rotating_market / PACKAGES[2])
    before = _snapshot(rotating_market)

    with pytest.raises(MarketFolderError) as refused:
        finish_rotation(rotating_market, NEW_KEY)

    assert str(refused.value) == (
        f"{PACKAGES[2]} is not the file the index lists (its sha256 and size differ); put the published file "
        "back before finishing the rotation"
    )
    assert _snapshot(rotating_market) == before


@pytest.mark.parametrize("days", [0, 366])
def test_finish_refuses_a_validity_out_of_range(rotating_market, days):
    before = _snapshot(rotating_market)

    with pytest.raises(MarketFolderError, match="valid_for_days must be 1 to 365"):
        finish_rotation(rotating_market, NEW_KEY, valid_for_days=days)

    assert _snapshot(rotating_market) == before


def test_a_finish_that_failed_after_two_packages_completes_when_run_again(rotating_market, old_key, monkeypatch):
    original_replace = os.replace
    packages_replaced = []

    def replace_failing_on_the_third_package(source, target):
        if os.path.relpath(target, rotating_market) in PACKAGES:
            if len(packages_replaced) == 2:
                raise OSError("No space left on device")
            packages_replaced.append(target)
        original_replace(source, target)

    monkeypatch.setattr(os, "replace", replace_failing_on_the_third_package)
    with pytest.raises(OSError, match="No space left on device"):
        finish_rotation(rotating_market, NEW_KEY)
    monkeypatch.setattr(os, "replace", original_replace)

    assert [_package_signed_with(rotating_market, path, NEW_KEY) for path in PACKAGES] == [True, True, False]
    assert _document(rotating_market, "market")["signing_keys"] == _listed((old_key, "retiring"), (NEW_KEY, "active"))
    assert _left_over(rotating_market) == []

    finished = finish_rotation(rotating_market, NEW_KEY)

    assert finished.resigned_packages == (PACKAGES[2],)
    assert check(rotating_market, NEW_KEY.public_key).problems == ()


# The command line


def test_cli_rotate_key_prints_both_keys_and_the_next_step(market, old_key, old_key_path, capsys):
    exit_code = main(
        ["market", "rotate-key", str(market), "--key", str(old_key_path), "--new-public-key", NEW_KEY.public_key.to_text()]
    )

    assert exit_code == 0
    old, new = old_key.public_key, NEW_KEY.public_key
    assert capsys.readouterr().out.splitlines() == [
        f"announced key {new.display_id} as the market's new key, replacing key {old.display_id}",
        f"retiring key id: {old.display_id}",
        f"retiring fingerprint: {old.fingerprint}",
        f"new key id: {new.display_id}",
        f"new fingerprint: {new.fingerprint}",
        "Give the new key id and fingerprint to the Superadmin of every EpicStaff that added this market, through "
        "a channel other than the market. Keep publishing with the retiring key; when they have confirmed it, run "
        f"`epicstaff-store market finish-rotation {market} --key <new secret key>`.",
    ]


@pytest.mark.parametrize(
    ("new_public_key", "message"),
    [("RWnot-a-key", "--new-public-key:"), (None, "is already listed in market.json")],
    ids=["malformed key", "a key already listed"],
)
def test_cli_rotate_key_refusals_are_usage_errors(market, old_key, old_key_path, new_public_key, message, capsys):
    before = _snapshot(market)
    text = new_public_key or old_key.public_key.to_text()

    exit_code = main(["market", "rotate-key", str(market), "--key", str(old_key_path), "--new-public-key", text])

    assert exit_code == 2
    assert message in capsys.readouterr().err
    assert _snapshot(market) == before


def test_cli_check_prints_the_rotation(rotating_market, old_key, capsys):
    assert main(["market", "check", str(rotating_market)]) == 0

    old, new = old_key.public_key, NEW_KEY.public_key
    assert capsys.readouterr().out.splitlines()[-1] == (
        f"rotating: retiring key {old.display_id} ({old.fingerprint}), new key {new.display_id} ({new.fingerprint})"
    )


def test_cli_publishing_with_the_new_key_during_the_rotation_is_a_usage_error(
    rotating_market, new_key_path, unpublished_package, capsys
):
    exit_code = main(["market", "add", str(rotating_market), str(unpublished_package), "--key", str(new_key_path)])

    assert exit_code == 2
    assert "it signs once market finish-rotation has run" in capsys.readouterr().err


def test_cli_finish_rotation_prints_the_count_the_sequence_and_the_retired_key(
    rotating_market, old_key, new_key_path, capsys
):
    exit_code = main(["market", "finish-rotation", str(rotating_market), "--key", str(new_key_path), "--valid-for-days", "14"])

    assert exit_code == 0
    new = NEW_KEY.public_key
    assert capsys.readouterr().out.splitlines() == [
        f"finished the rotation to key {new.display_id}: re-signed 3 packages (index sequence 5)",
        f"retired key id: {old_key.public_key.display_id}",
        f"key id: {new.display_id}",
        f"fingerprint: {new.fingerprint}",
    ]
    index = _document(rotating_market, "index")
    assert _timestamp(index["expires_at"]) - _timestamp(index["generated_at"]) == timedelta(days=14)


def test_cli_finish_rotation_without_a_rotation_is_a_usage_error(market, new_key_path, capsys):
    before = _snapshot(market)

    assert main(["market", "finish-rotation", str(market), "--key", str(new_key_path)]) == 2

    assert "the market is not rotating its key" in capsys.readouterr().err
    assert _snapshot(market) == before


class _Killed(BaseException):
    """The process stopping between two writes: nothing after it runs."""


FINAL_FILES = (
    "revocations.json",
    "index.json",
    "market.json",
    "revocations.json.minisig",
    "index.json.minisig",
    "market.json.minisig",
)


def _killed_on_replacing(monkeypatch, market, name):
    original_replace = os.replace

    def replace_killed(source, target):
        if os.path.relpath(target, market) == name:
            raise _Killed
        original_replace(source, target)

    monkeypatch.setattr(os, "replace", replace_killed)


def _left_over(market):
    return sorted(path.name for path in market.rglob(".*") if path.is_file())


@pytest.mark.parametrize("name", FINAL_FILES)
def test_a_finish_stopped_while_replacing_the_final_files_completes_when_run_again(
    rotating_market, old_key, monkeypatch, name
):
    _killed_on_replacing(monkeypatch, rotating_market, name)
    with pytest.raises(_Killed):
        finish_rotation(rotating_market, NEW_KEY)
    monkeypatch.undo()

    finished = finish_rotation(rotating_market, NEW_KEY)

    assert finished == FinishedRotation(new=NEW_KEY.public_key, retired=(), resigned_packages=(), index_sequence=5)
    assert check(rotating_market, NEW_KEY.public_key).problems == ()
    assert _document(rotating_market, "market")["signing_keys"] == _listed((NEW_KEY, "active"))
    assert _left_over(rotating_market) == []


@pytest.mark.parametrize("name", ["market.json", "index.json.minisig"])
def test_a_finish_stopped_inside_a_pair_leaves_a_folder_no_other_command_reads(rotating_market, monkeypatch, name):
    """Why the final files are resumable at all: without the next run, the folder is broken."""
    _killed_on_replacing(monkeypatch, rotating_market, name)
    with pytest.raises(_Killed):
        finish_rotation(rotating_market, NEW_KEY)
    monkeypatch.undo()

    assert not check(rotating_market).ok


def test_a_finish_stopped_inside_a_pair_and_run_again_with_another_key_keeps_what_repairs_it(
    rotating_market, old_key, monkeypatch
):
    _killed_on_replacing(monkeypatch, rotating_market, "market.json.minisig")
    with pytest.raises(_Killed):
        finish_rotation(rotating_market, NEW_KEY)
    monkeypatch.undo()
    staged = _left_over(rotating_market)

    with pytest.raises(MarketFolderError, match="run it again with the secret key of the market's new key"):
        finish_rotation(rotating_market, old_key)

    assert _left_over(rotating_market) == staged != []
    finish_rotation(rotating_market, NEW_KEY)
    assert check(rotating_market, NEW_KEY.public_key).problems == ()


def test_staged_final_files_of_a_run_that_moved_none_are_dropped_by_a_run_with_another_key(
    rotating_market, old_key, monkeypatch
):
    _killed_on_replacing(monkeypatch, rotating_market, "revocations.json")
    with pytest.raises(_Killed):
        finish_rotation(rotating_market, NEW_KEY)
    monkeypatch.undo()

    with pytest.raises(MarketFolderError, match="is not the market's new key"):
        finish_rotation(rotating_market, old_key)

    assert _left_over(rotating_market) == []


def test_staged_final_files_are_dropped_when_the_market_published_since(
    rotating_market, old_key, unpublished_package, monkeypatch
):
    _killed_on_replacing(monkeypatch, rotating_market, "revocations.json")
    with pytest.raises(_Killed):
        finish_rotation(rotating_market, NEW_KEY)
    monkeypatch.undo()
    added = add_package(rotating_market, unpublished_package, old_key)

    finished = finish_rotation(rotating_market, NEW_KEY)

    assert finished.resigned_packages == (added.package_path,)
    assert finished.index_sequence == 6
    index = _read(rotating_market, "index", [NEW_KEY.public_key]).document
    assert [version.version for version in index.plugins[0].versions] == ["0.4.0", "0.3.0", "0.2.0", "0.1.0"]
    assert check(rotating_market, NEW_KEY.public_key).problems == ()
    assert _left_over(rotating_market) == []


def test_staged_final_files_are_dropped_when_the_run_stopped_among_the_packages(rotating_market, monkeypatch):
    """A process killed while it replaces packages leaves the staged final files behind (no
    clean-up runs); they name packages that are not all in place yet, so the next run drops them
    and re-signs the rest."""
    original_unlink = Path.unlink

    def unlink_except_staged_final_files(path, missing_ok=False):
        if not path.name.endswith(".finishing"):
            original_unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink_except_staged_final_files)
    _killed_on_replacing(monkeypatch, rotating_market, PACKAGES[1])
    with pytest.raises(_Killed):
        finish_rotation(rotating_market, NEW_KEY)
    monkeypatch.undo()
    assert any(name.endswith(".finishing") for name in _left_over(rotating_market))

    finished = finish_rotation(rotating_market, NEW_KEY)

    assert finished.resigned_packages == PACKAGES[1:]
    assert check(rotating_market, NEW_KEY.public_key).problems == ()
    assert _left_over(rotating_market) == []


def _market_with_two_active_keys(market, old_key):
    other = generate_secret_key()
    document = _document(market, "market")
    document["signing_keys"] = _listed((old_key, "active"), (other, "active"))
    _write_market(market, document, old_key)
    rotate_key(market, old_key, NEW_KEY.public_key)
    return other


@pytest.mark.parametrize("publisher", ["the other active key", "the new key"])
def test_publishing_with_an_active_key_of_a_market_with_several_never_names_it_the_new_key(
    market, old_key, unpublished_package, publisher
):
    other = _market_with_two_active_keys(market, old_key)
    key = other if publisher == "the other active key" else NEW_KEY
    before = _snapshot(market)

    with pytest.raises(MarketFolderError) as refused:
        add_package(market, unpublished_package, key)

    assert str(refused.value) == (
        f"key {key.public_key.display_id} may not publish while the market rotates its key away from "
        f"{old_key.public_key.display_id}: market.json lists {other.public_key.display_id}, "
        f"{NEW_KEY.public_key.display_id} as active, and until market finish-rotation has run only the "
        f"retiring key {old_key.public_key.display_id} publishes"
    )
    assert _snapshot(market) == before
