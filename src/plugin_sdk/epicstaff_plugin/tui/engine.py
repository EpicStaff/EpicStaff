"""Task flows as data, and the engine that runs them without a screen.

A `Flow` is a list of `Step`s. A step names an existing command (`market dev upload`) and where
each of its arguments comes from:

- `Fixed(value)`: always this value;
- `Known(name)`: a value the flow knows: chosen in an earlier step, found in the plugin folder
  (`detect`) or remembered for it (`state`);
- `FromStep(step, field)`: a field of an earlier step's result (`pack`'s `path`);
- `Asked(default)`: the person fills it in on the step's form, starting from `default`.

After a step succeeds, `remember` copies fields of its result into what the flow knows, so a
later step (or a later visit: `state`) reads them. A step may let the person `choose` a row of a
list it got, `then` run another step at once and show it inside itself (Pack, then verify), be
`watch`ed until a field leaves a waiting state (the market's check), and offer `views`: other
steps that read more about the same thing (findings, the build log).

A step without a command is a choice made on this machine: its values are its result.

`FlowRun` runs a flow's steps through a runner (`cli.invoke.invoke` by default) and knows which
is next. It holds no business logic: what a command does, and whether it may, is the command's.
"""

import time
from collections.abc import Callable, Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from epicstaff_plugin.cli.events import Listener
from epicstaff_plugin.cli.invoke import CommandResult, invoke
from epicstaff_plugin.cli.market_service.confirm import Person
from epicstaff_plugin.cli.output import EXIT_TRY_LATER
from epicstaff_plugin.tui.catalog import TEXT, Argument, Catalog, argv, shown_command_line


@dataclass(frozen=True)
class Fixed:
    value: Any


@dataclass(frozen=True)
class Known:
    name: str


@dataclass(frozen=True)
class FromStep:
    step: str
    field: str


@dataclass(frozen=True)
class Asked:
    default: "Fixed | Known | FromStep | None" = None
    label: str | None = None
    """The form's label; None: the command's own (its prompt, or its option's name)."""
    kind: str = TEXT
    """For a step without a command, the kind of value (`catalog`'s kinds); a command's
    argument has its own."""
    when: str | None = None
    """A known name: the value is given only while it is true (`needs_local_wheel`); else the
    argument is left out and not asked."""
    only_when_missing: bool = False
    """Asked only when its default found nothing (a detected folder or file)."""


Source = Fixed | Known | FromStep | Asked


@dataclass(frozen=True)
class Choose:
    """Pick one row of the step's result; `remember` copies its fields (context name -> row
    field, a dotted path)."""

    remember: Mapping[str, str]
    columns: tuple[str, ...]
    rows: str = "results"
    """Where the list is in the result: a dotted path; `""` for the result itself."""
    flatten: Callable[[Any], list[dict[str, Any]]] | None = None
    """Builds the rows itself, for a result whose list is nested (the kept profiles)."""


@dataclass(frozen=True)
class Watch:
    """Run the step again while `field` of its result is one of `waiting`."""

    field: str
    waiting: frozenset[str]
    refused: frozenset[str] = frozenset()
    """Values that end the watch as a failure of the step (a failed or rejected build)."""
    first_seconds: float = 5.0
    max_seconds: float = 30.0


@dataclass(frozen=True)
class Step:
    key: str
    title: str
    command: str | None
    arguments: Mapping[str, Source] = field(default_factory=dict)
    explain: str = ""
    remember: Mapping[str, str] = field(default_factory=dict)
    """Context name -> dotted field of the result (a field of the values, for no command)."""
    sets: Mapping[str, Any] = field(default_factory=dict)
    """Context name -> a fixed value, remembered when the step succeeds (a build submitted)."""
    choose: Choose | None = None
    then: str | None = None
    watch: Watch | None = None
    views: tuple[str, ...] = ()
    confirm: str | None = None
    """A question the person answers yes to before it runs."""
    roles: frozenset[str] = frozenset()
    """Only for accounts of these kinds; empty: for every one."""
    inner: bool = False
    """Run only as another step's `then` or view, never listed on its own."""
    optional: bool = False
    """Not on the usual path: listed, never proposed as the next step."""


@dataclass(frozen=True)
class Flow:
    key: str
    title: str
    summary: str
    steps: tuple[Step, ...]
    resume: str | None = None
    """A watched step the flow opens at while a wait left earlier is still going on (the market
    check of an uploaded build)."""
    resume_while: str | None = None
    """The context name holding the state the resumed step's result was last seen in: the flow
    resumes only while it is one of the step's waiting states."""

    def step(self, key: str) -> Step:
        for step in self.steps:
            if step.key == key:
                return step
        raise KeyError(f"flow {self.key} has no step {key}")


class Runner(Protocol):
    def __call__(
        self,
        command_line: Sequence[str],
        *,
        person: Person | None = None,
        listener: Listener | None = None,
    ) -> CommandResult: ...


@dataclass(frozen=True)
class FormField:
    """One value the person fills in for a step."""

    argument: Argument
    label: str
    value: Any


DONE = "done"
FAILED = "failed"
WATCHING = "watching"
READY = "ready"
BLOCKED = "blocked"


class FlowRun:
    """One run of a flow: what it knows, and each step's last result."""

    def __init__(
        self,
        flow: Flow,
        catalog: Catalog,
        known: MutableMapping[str, Any],
        *,
        runner: Runner = invoke,
        on_remember: Callable[[Mapping[str, Any]], None] | None = None,
    ):
        self.flow = flow
        self.catalog = catalog
        self.known = known
        self.results: dict[str, CommandResult] = {}
        self._runner = runner
        self._on_remember = on_remember

    # --- what a step would run ----------------------------------------------------------------

    def steps(self) -> list[Step]:
        """The steps listed for the person: not the inner ones, not another role's."""
        role = self.known.get("role")
        return [
            step
            for step in self.flow.steps
            if not step.inner and (not step.roles or role is None or role in step.roles)
        ]

    def proposed(self, step: Step) -> dict[str, Any]:
        """Each argument's value as its source gives it now; None when it has none yet."""
        return {name: self._value(source) for name, source in step.arguments.items()}

    def form(self, step: Step) -> list[FormField]:
        """The values the person fills in, in the order the step names them."""
        command = self.catalog.get(step.command) if step.command is not None else None
        proposed = self.proposed(step)
        fields = []
        for name, source in step.arguments.items():
            if not isinstance(source, Asked) or not self._applies(source):
                continue
            if source.only_when_missing and proposed[name] not in (None, "", []):
                continue
            argument = (
                command.argument(name) if command is not None else _choice_argument(name, source)
            )
            if argument is None:
                raise KeyError(f"{step.command} has no argument {name}")
            fields.append(FormField(argument, source.label or argument.label, proposed[name]))
        return fields

    def values(self, step: Step, given: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """The values the step runs with: proposed, then what the person gave, then the market
        and profile the flow signed in with, unless the step names its own."""
        values = {**self.proposed(step), **(given or {})}
        if step.command is None or not self.catalog.get(step.command).takes_market:
            return values
        # A step that names the market or the profile itself (signing in) gets no other.
        market = self.known.get("market")
        if market and "market" not in step.arguments:
            values["market"] = market
            values["allow_http"] = str(market).startswith("http://")
        if self.known.get("profile") and "profile" not in step.arguments:
            values["profile"] = self.known["profile"]
        return values

    def missing(self, step: Step, given: Mapping[str, Any] | None = None) -> list[str]:
        """The labels of the required values the step has none for yet."""
        if step.command is None:
            return [
                name for name, value in self.values(step, given).items() if value in (None, "", [])
            ]
        command = self.catalog.get(step.command)
        values = self.values(step, given)
        return [
            argument.label
            for argument in command.arguments
            if argument.required and values.get(argument.name) in (None, "", [])
        ]

    def command_line(self, step: Step, given: Mapping[str, Any] | None = None) -> list[str]:
        if step.command is None:
            return []
        return argv(self.catalog.get(step.command), self.values(step, given))

    def shown_command_line(self, step: Step, given: Mapping[str, Any] | None = None) -> str:
        """The same command for a person to read or copy, secrets hidden."""
        if step.command is None:
            return ""
        return shown_command_line(self.catalog.get(step.command), self.values(step, given))

    # --- running ----------------------------------------------------------------------------------

    def run(
        self,
        step: Step,
        given: Mapping[str, Any] | None = None,
        *,
        person: Person | None = None,
        listener: Listener | None = None,
    ) -> CommandResult:
        """Run `step` (and its `then` step when it succeeds); its result. What the step
        remembers is remembered only once its `then` step succeeded too: a package that fails
        its verification is not one to upload."""
        if step.command is None:
            values = self.values(step, given)
            result = CommandResult((), 0, data=values)
        else:
            result = self._runner(self.command_line(step, given), person=person, listener=listener)
        self.results[step.key] = result
        if result.ok:
            if step.then is not None:
                then = self.run(self.flow.step(step.then), person=person, listener=listener)
                if not then.ok:
                    return result
            self._remember(step.remember, result.data)
            self._remember({name: name for name in step.sets}, step.sets)
        return result

    def rows(self, step: Step) -> list[dict[str, Any]]:
        """The rows the person chooses from, from the step's last result."""
        result = self.results.get(step.key)
        if step.choose is None or result is None or not result.ok:
            return []
        if step.choose.flatten is not None:
            return step.choose.flatten(result.data)
        found = lookup(result.data, step.choose.rows)
        if not isinstance(found, list) and isinstance(result.data, list):
            # A market that answers a list without the `{count, results}` around it.
            found = result.data
        return [row for row in found if isinstance(row, dict)] if isinstance(found, list) else []

    def choose(self, step: Step, row: Mapping[str, Any]) -> None:
        """Remember the chosen row's fields, as the step's `choose` names them."""
        if step.choose is not None:
            self._remember(step.choose.remember, row)

    def watching(self, step: Step) -> bool:
        """Whether the step's last result is still in a waiting state."""
        result = self.results.get(step.key)
        if step.watch is None or result is None or not result.ok:
            return False
        return lookup(result.data, step.watch.field) in step.watch.waiting

    def watch(
        self,
        step: Step,
        *,
        listener: Listener | None = None,
        stopped: Callable[[], bool] = lambda: False,
    ) -> CommandResult:
        """Follow a watched step whose last result is still waiting: wait, ask again, until the
        result leaves the waiting states, the step fails, or `stopped` says the person left.

        The wait starts at 5 seconds and doubles to 30. A market that says try later (it is
        unreachable, answers a 5xx or a 429) does not end the watch: the last state seen stays,
        and it is asked again after its `retry_after`, or the next wait when it names none.
        """
        assert step.watch is not None
        delay = step.watch.first_seconds
        result = self.results[step.key]
        while self.watching(step):
            if not _waited(delay, stopped):
                break
            latest = self.run(step, listener=listener)
            delay = min(delay * 2, step.watch.max_seconds)
            if latest.exit_code != EXIT_TRY_LATER:
                result = latest
                continue
            self.results[step.key] = result
            retry_after = (latest.error or {}).get("retry_after")
            if isinstance(retry_after, int | float) and retry_after > delay:
                delay = float(retry_after)
            if listener is not None:
                message = f"{latest.message or 'the market cannot answer now'}; asking again in {delay:g} s"
                listener({"event": "note", "message": message})
        return result

    def state(self, step: Step) -> str:
        result = self.results.get(step.key)
        if result is not None:
            if not result.ok or self._refused(step, result) or self._then_failed(step):
                return FAILED
            return WATCHING if self.watching(step) else DONE
        if step.command is None and not self.missing(step):
            # A choice made on this machine that is known already, from earlier or detected.
            return DONE
        return BLOCKED if self.missing(step) and not self._asks(step) else READY

    def first_step(self) -> Step:
        """Where the flow opens: its resume step while the wait it left is still going on,
        else the next one."""
        if self.flow.resume is not None:
            resume = self.flow.step(self.flow.resume)
            last_seen = self.known.get(self.flow.resume_while) if self.flow.resume_while else None
            waiting = resume.watch is not None and last_seen in resume.watch.waiting
            if waiting and self.state(resume) == READY and not self.missing(resume):
                return resume
        return self.next_step() or self.steps()[0]

    def next_step(self) -> Step | None:
        """The first listed step on the usual path that has not succeeded."""
        for step in self.steps():
            if step.optional:
                continue
            if self.state(step) != DONE:
                return step
        return None

    # --- inside -----------------------------------------------------------------------------------

    def _then_failed(self, step: Step) -> bool:
        then = self.results.get(step.then) if step.then is not None else None
        return then is not None and not then.ok

    def _refused(self, step: Step, result: CommandResult) -> bool:
        watch = step.watch
        return watch is not None and lookup(result.data, watch.field) in watch.refused

    def _applies(self, source: Asked) -> bool:
        return source.when is None or bool(self.known.get(source.when))

    def _asks(self, step: Step) -> bool:
        return any(isinstance(source, Asked) for source in step.arguments.values())

    def _value(self, source: Source | None) -> Any:
        match source:
            case None:
                return None
            case Fixed(value=value):
                return value
            case Known(name=name):
                return self.known.get(name)
            case FromStep(step=key, field=name):
                result = self.results.get(key)
                return lookup(result.data, name) if result is not None and result.ok else None
            case Asked(default=default):
                return self._value(default) if self._applies(source) else None
        raise AssertionError(f"unknown source {source!r}")

    def _remember(self, names: Mapping[str, str], data: Any) -> None:
        remembered = {name: lookup(data, path) for name, path in names.items()}
        remembered = {name: value for name, value in remembered.items() if value is not None}
        if not remembered:
            return
        self.known.update(remembered)
        if self._on_remember is not None:
            self._on_remember(remembered)


def _choice_argument(name: str, source: Asked) -> Argument:
    """The value a step without a command asks for, described as a command's argument is."""
    return Argument(
        name=name,
        flags=(),
        positional=False,
        required=True,
        kind=source.kind,
        multiple=False,
        choices=None,
        default=None,
        help="",
        label=source.label or name.replace("_", " ").capitalize(),
    )


def lookup(data: Any, path: str) -> Any:
    """`data`'s field at a dotted path (`account.kind`); `""` is `data` itself."""
    value = data
    for part in path.split(".") if path else ():
        if not isinstance(value, Mapping):
            return None
        value = value.get(part)
    return value


def _waited(seconds: float, stopped: Callable[[], bool]) -> bool:
    """Wait `seconds`, a second at a time so a person leaving is noticed; whether it was waited
    to the end."""
    waited = 0.0
    while waited < seconds:
        if stopped():
            return False
        time.sleep(min(1.0, seconds - waited))
        waited += 1.0
    return not stopped()
