"""The flow engine, without a screen: a step's arguments come from what earlier steps gave, a
step's `then` runs right after it succeeds, a failure stops there and remembers nothing, a step
whose `then` fails has failed too, and a step that needs an earlier result waits for it. The
commands are the real ones, run in this process. Watching a build waits before asking again and
outlasts a market that says try later. Every flow names commands and arguments the parser has."""

from types import SimpleNamespace

from epicstaff_plugin.cli.invoke import CommandResult, invoke
from epicstaff_plugin.tui import engine as engine_module
from epicstaff_plugin.tui.catalog import Catalog
from epicstaff_plugin.tui.engine import (
    BLOCKED,
    DONE,
    FAILED,
    Asked,
    Flow,
    FlowRun,
    FromStep,
    Known,
    Step,
    Watch,
)
from epicstaff_plugin.tui.flows import FLOWS

SIGN_A_PACKAGE = Flow(
    key="sign-a-package",
    title="Sign a package",
    summary="",
    steps=(
        Step("key", "Create a key", "keygen", {"out": Known("key_prefix")}, remember={"key": "secret_key_path"}),
        Step(
            "pack",
            "Pack",
            "pack",
            {
                "source": Known("folder"),
                "spa_dir": Known("spa_dir"),
                "key": Known("key"),
                "out": Asked(Known("package")),
            },
            remember={"package_built": "path"},
            then="verify",
        ),
        Step("verify", "Verify", "verify", {"package": FromStep("pack", "path")}, inner=True),
    ),
)


def _run(plugin_source, tmp_path, runner=invoke, **known):
    source, spa = plugin_source
    values = {
        "folder": str(source),
        "spa_dir": str(spa),
        "key_prefix": str(tmp_path / "keys" / "signing"),
        "package": str(tmp_path / "weather.esplugin"),
        **known,
    }
    remembered = {}
    flow_run = FlowRun(SIGN_A_PACKAGE, Catalog.load(), values, runner=runner, on_remember=remembered.update)
    return flow_run, remembered


def test_each_step_runs_with_what_the_earlier_steps_gave(plugin_source, tmp_path):
    (tmp_path / "keys").mkdir()
    flow_run, remembered = _run(plugin_source, tmp_path)

    assert flow_run.run(SIGN_A_PACKAGE.step("key")).ok
    packed = flow_run.run(SIGN_A_PACKAGE.step("pack"))

    assert packed.ok and packed.data["signed"] is True
    verified = flow_run.results["verify"]
    assert verified.ok
    assert verified.data["path"] == str(tmp_path / "weather.esplugin")
    assert verified.data["key_id"] == packed.data["key_id"]
    assert remembered == {"key": str(tmp_path / "keys" / "signing.key"), "package_built": str(tmp_path / "weather.esplugin")}
    assert flow_run.next_step() is None


def test_a_failed_step_runs_nothing_after_it_and_remembers_nothing(plugin_source, tmp_path):
    flow_run, remembered = _run(plugin_source, tmp_path, key=str(tmp_path / "missing.key"))

    packed = flow_run.run(SIGN_A_PACKAGE.step("pack"))

    assert packed.exit_code == 2 and packed.code == "usage"
    assert flow_run.state(SIGN_A_PACKAGE.step("pack")) == FAILED
    assert "verify" not in flow_run.results
    assert remembered == {}


def test_a_step_that_needs_an_earlier_result_waits_for_it(plugin_source, tmp_path):
    flow_run, _ = _run(plugin_source, tmp_path)
    verify = SIGN_A_PACKAGE.step("verify")

    assert flow_run.state(verify) == BLOCKED


def test_a_package_that_fails_its_verification_fails_the_pack_step_and_is_not_remembered(plugin_source, tmp_path):
    def verification_fails(command_line, **options):
        if command_line[0] == "verify":
            return CommandResult(tuple(command_line), 1, error={"code": "signature_invalid", "message": "bad"})
        return invoke(command_line, **options)

    (tmp_path / "keys").mkdir()
    flow_run, remembered = _run(plugin_source, tmp_path, runner=verification_fails)
    flow_run.run(SIGN_A_PACKAGE.step("key"))

    flow_run.run(SIGN_A_PACKAGE.step("pack"))

    assert flow_run.state(SIGN_A_PACKAGE.step("pack")) == FAILED
    assert flow_run.next_step().key == "pack"
    assert "package_built" not in remembered


BUILD = "rel-1"
CHECKING = Flow(
    key="check",
    title="Check",
    summary="",
    steps=(
        Step(
            "check",
            "Market check",
            "market dev builds status",
            {"release_id": Known("release")},
            watch=Watch(field="state", waiting=frozenset({"checking"})),
        ),
    ),
)


def test_watching_waits_before_asking_again_and_outlasts_a_market_that_says_try_later(monkeypatch):
    slept = []
    monkeypatch.setattr(engine_module, "time", SimpleNamespace(sleep=slept.append))
    try_later = CommandResult((), 7, error={"code": "rate_limited", "message": "slow down", "retry_after": 12})
    answers = iter(
        [
            CommandResult((), 0, data={"state": "checking"}),
            try_later,
            CommandResult((), 0, data={"state": "ready"}),
        ]
    )
    asked_after = []

    def market(command_line, **options):
        asked_after.append(sum(slept))
        return next(answers)

    flow_run = FlowRun(CHECKING, Catalog.load(), {"release": BUILD}, runner=market)
    step = CHECKING.step("check")
    flow_run.run(step)

    result = flow_run.watch(step)

    assert result.data == {"state": "ready"}
    assert flow_run.state(step) == DONE
    assert asked_after == [0, 5, 17]



def test_every_flow_names_commands_and_arguments_the_parser_has():
    catalog = Catalog.load()
    for flow in FLOWS:
        keys = {step.key for step in flow.steps}
        for step in flow.steps:
            assert {step.then, *step.views} - {None} <= keys, f"{flow.key}/{step.key}"
            if step.command is None:
                continue
            command = catalog.get(step.command)
            unknown = {name for name in step.arguments if command.argument(name) is None}
            assert not unknown, f"{flow.key}/{step.key}: {step.command} has no {unknown}"
