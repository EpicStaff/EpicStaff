"""What the terminal UI runs without a screen. Packing verifies the package it wrote, and a
package whose verification fails is no package to upload. Watching a build waits before asking
again, outlasts a market that says try later, and ends when the build leaves the market check."""

from types import SimpleNamespace

from epicstaff_plugin.cli.invoke import CommandResult, invoke
from epicstaff_plugin.tui import engine as engine_module
from epicstaff_plugin.tui.engine import BUILD_CHECK, pack_and_verify, watch


def _pack_command(plugin_source, tmp_path, key):
    source, spa = plugin_source
    return ["pack", str(source), "--spa-dir", str(spa), "--key", key, "--out", str(tmp_path / "weather.esplugin")]


def _key(tmp_path):
    result = invoke(["keygen", "--out", str(tmp_path / "signing")])
    assert result.ok
    return result.data["secret_key_path"]


def test_packing_verifies_the_package_it_wrote(plugin_source, tmp_path):
    packed = pack_and_verify(invoke, _pack_command(plugin_source, tmp_path, _key(tmp_path)))

    assert packed.ok
    assert packed.path == str(tmp_path / "weather.esplugin")
    assert packed.verify.data["path"] == packed.path
    assert packed.verify.data["key_id"] == packed.pack.data["key_id"]


def test_a_package_that_fails_its_verification_is_no_package_to_upload(plugin_source, tmp_path):
    def verification_fails(command_line, **options):
        if command_line[0] == "verify":
            return CommandResult(tuple(command_line), 1, error={"code": "signature_invalid", "message": "bad"})
        return invoke(command_line, **options)

    packed = pack_and_verify(verification_fails, _pack_command(plugin_source, tmp_path, _key(tmp_path)))

    assert not packed.ok and packed.path is None
    assert packed.failure is packed.verify


def test_watching_waits_before_asking_again_and_outlasts_a_market_that_says_try_later(monkeypatch):
    slept = []
    monkeypatch.setattr(engine_module, "time", SimpleNamespace(sleep=slept.append))
    try_later = CommandResult((), 7, error={"code": "rate_limited", "message": "slow down", "retry_after": 12})
    answers = iter([try_later, CommandResult((), 0, data={"state": "checking"}), CommandResult((), 0, data={"state": "ready"})])
    asked_after, seen = [], []

    def ask():
        asked_after.append(sum(slept))
        return next(answers)

    result = watch(ask, CommandResult((), 0, data={"state": "verifying"}), BUILD_CHECK, seen=lambda latest: seen.append(latest.data["state"]))

    assert result.data == {"state": "ready"}
    assert asked_after == [5, 17, 41]  # 5 s, the 12 s asked for, then doubling from there
    assert seen == ["checking", "ready"]


def test_a_person_leaving_ends_the_watch_with_the_last_state_seen(monkeypatch):
    monkeypatch.setattr(engine_module, "time", SimpleNamespace(sleep=lambda seconds: None))
    first = CommandResult((), 0, data={"state": "checking"})

    result = watch(lambda: CommandResult((), 0, data={"state": "ready"}), first, BUILD_CHECK, stopped=lambda: True)

    assert result is first
