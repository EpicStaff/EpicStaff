"""The terminal UI's screens: home, a task flow, every command, one command's form, and the
dialogs a command opens to ask the person something.

A command runs in a worker thread (`cli.invoke`); its events are written to the screen's log as
they come, and a question it asks (a password, a code) opens `AnswerScreen` and waits for it.
A masked field's text goes to the command and is cleared; it is never logged or kept.
"""

import contextlib
import threading
from collections.abc import Mapping
from typing import Any

from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, Footer, Header, Input, Label, OptionList, RichLog, Static
from textual.widgets.option_list import Option

from epicstaff_plugin.cli.human import shown_text
from epicstaff_plugin.cli.invoke import CommandResult
from epicstaff_plugin.tui import presenting
from epicstaff_plugin.tui.catalog import NOT_IN_UI, Command
from epicstaff_plugin.tui.engine import (
    BLOCKED,
    DONE,
    FAILED,
    WATCHING,
    Asked,
    Fixed,
    Flow,
    FlowRun,
    Known,
    Step,
)
from epicstaff_plugin.tui.flows import FLOWS
from epicstaff_plugin.tui.session import Session, Status
from epicstaff_plugin.tui.widgets import ArgumentForm, ResultView, plain

STEP_MARKS = {DONE: "✓", FAILED: "✗", WATCHING: "…", BLOCKED: "·"}
ALL_COMMANDS = "all-commands"


# --- dialogs ------------------------------------------------------------------------------------


class AnswerScreen(ModalScreen[str | None]):
    """A question a command asks the person: a password or a code in a masked field."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, prompt: str, *, secret: bool):
        super().__init__()
        self._prompt_text = prompt.strip().rstrip(":").strip()
        self._is_secret = secret

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(plain(self._prompt_text), classes="dialog-title")
            yield Input(password=self._is_secret, id="answer")
            if self._is_secret:
                yield Label(
                    plain("Typed here and sent to the command only: never shown, logged or kept."),
                    classes="dialog-help",
                )
            with Horizontal(classes="dialog-buttons"):
                yield Button(plain("OK"), variant="primary", id="ok")
                yield Button(plain("Cancel"), id="cancel")

    @on(Input.Submitted, "#answer")
    @on(Button.Pressed, "#ok")
    def submit(self) -> None:
        field = self.query_one("#answer", Input)
        answer = field.value
        field.value = ""
        self.dismiss(answer)

    @on(Button.Pressed, "#cancel")
    def action_cancel(self) -> None:
        self.query_one("#answer", Input).value = ""
        self.dismiss(None)


class ReadScreen(ModalScreen[None]):
    """Text for the person's eyes only (a new two-factor secret, recovery codes)."""

    def __init__(self, text: str):
        super().__init__()
        self._shown_text = text

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static(
                plain(
                    presenting.text(self._shown_text)
                    if "\n" not in self._shown_text
                    else shown_text(self._shown_text)
                )
            )
            yield Label(plain("Shown only now, and not kept by this tool."), classes="dialog-help")
            with Horizontal(classes="dialog-buttons"):
                yield Button(plain("I have kept it"), variant="primary", id="done")

    @on(Button.Pressed, "#done")
    def done(self) -> None:
        self.dismiss(None)


class ConfirmScreen(ModalScreen[bool]):
    BINDINGS = [Binding("escape", "no", "No")]

    def __init__(self, question: str):
        super().__init__()
        self._question_text = question

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(plain(self._question_text), classes="dialog-title")
            with Horizontal(classes="dialog-buttons"):
                yield Button(plain("Yes"), variant="warning", id="yes")
                yield Button(plain("No"), id="no")

    @on(Button.Pressed, "#yes")
    def yes(self) -> None:
        self.dismiss(True)

    @on(Button.Pressed, "#no")
    def action_no(self) -> None:
        self.dismiss(False)


# --- home --------------------------------------------------------------------------------------


class HomeScreen(Screen[None]):
    """Where things stand, and the task flows, the next sensible one first marked."""

    AUTO_FOCUS = "#flows"
    BINDINGS = [
        Binding("c", "commands", "All commands"),
        Binding("r", "refresh", "Refresh"),
        Binding("q", "app.quit", "Quit"),
    ]

    def __init__(self, session: Session):
        super().__init__()
        self.session = session
        self._next_flow: str | None = None

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll():
            yield Static(plain("Checking where things stand..."), id="status")
            yield Label(plain("What do you want to do?"), classes="section-title")
            yield OptionList(id="flows")
        yield Footer()

    def on_mount(self) -> None:
        self._fill_flows()
        self.action_refresh()

    def on_screen_resume(self) -> None:
        self.action_refresh()

    def action_refresh(self) -> None:
        self._load_status()

    def action_commands(self) -> None:
        self.app.push_screen(CommandsScreen(self.session))

    @work(thread=True, exclusive=True, group="status")
    def _load_status(self) -> None:
        offline = self.session.status(ask_market=False)
        self.app.call_from_thread(self._show_status, offline, checking=offline.market is not None)
        if offline.market is not None:
            self.app.call_from_thread(self._show_status, self.session.status(), checking=False)

    def _show_status(self, status: Status, *, checking: bool) -> None:
        self.query_one("#status", Static).update(plain(status_lines(status, checking=checking)))
        self._next_flow = status.next_flow
        self._fill_flows()

    def _fill_flows(self) -> None:
        options = self.query_one("#flows", OptionList)
        highlighted = 0
        prompts = []
        for index, candidate in enumerate(FLOWS):
            marker = "  ← next" if candidate.key == self._next_flow else ""
            if marker:
                highlighted = index
            prompts.append(
                Option(plain(f"{candidate.title}{marker}\n  {candidate.summary}"), id=candidate.key)
            )
        prompts.append(
            Option(
                plain("All commands\n  every command, with a form made from its arguments"),
                id=ALL_COMMANDS,
            )
        )
        options.set_options(prompts)
        options.highlighted = highlighted

    @on(OptionList.OptionSelected, "#flows")
    def open_flow(self, event: OptionList.OptionSelected) -> None:
        if event.option.id == ALL_COMMANDS:
            self.action_commands()
            return
        chosen = next(candidate for candidate in FLOWS if candidate.key == event.option.id)
        self.app.push_screen(FlowScreen(self.session, chosen))


def status_lines(status: Status, *, checking: bool) -> list[str]:
    """The home checklist: ✓ done, ✗ to do, … being checked."""
    lines = []
    if status.market is None:
        lines.append("✗ Not signed in to a market")
    else:
        who = presenting.text(status.email or status.profile)
        role = f" ({presenting.text(status.role)})" if status.role else ""
        expires = f", until {presenting.text(status.expires_at)}" if status.expires_at else ""
        lines.append(
            f"✓ Signed in as {who}{role} at {presenting.text(status.market)}, "
            f"profile {presenting.text(status.profile)}{expires}"
        )
    if status.key is None:
        lines.append("✗ No signing key chosen")
    elif status.key_registered is True:
        lines.append(f"✓ Signing key {presenting.text(status.key)} is registered")
    elif status.key_registered is False:
        lines.append(
            f"✗ Signing key {presenting.text(status.key)} is not registered with the market"
        )
    else:
        mark = "…" if checking else "?"
        lines.append(f"{mark} Signing key {presenting.text(status.key)}: registration not checked")
    if status.folder is None:
        lines.append("· No plugin folder here (a folder with manifest.json)")
    else:
        folder = status.folder
        lines.append(
            f"✓ Plugin folder {presenting.text(folder.path)}: "
            f"{presenting.text(folder.plugin_id)} {presenting.text(folder.version)}"
        )
    return lines


# --- a flow ------------------------------------------------------------------------------------


class FlowScreen(Screen[None]):
    """A task flow: its steps on the left, the chosen step's form, result and log."""

    AUTO_FOCUS = "#steps"
    BINDINGS = [
        Binding("escape", "back", "Back"),
        Binding("c", "commands", "All commands"),
    ]

    def __init__(self, session: Session, flow: Flow):
        super().__init__()
        self.session = session
        self.flow = flow
        self.flow_run: FlowRun = session.flow_run(flow)
        self.step: Step = self.flow_run.first_step()
        self._stop_watching = threading.Event()
        self._command_running = False
        self._form_number = 0

    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal():
            yield OptionList(id="steps")
            with VerticalScroll(id="panel"):
                yield Static(id="step-title")
                yield Static(id="step-explain")
                yield Vertical(id="form-holder")
                with Horizontal(id="actions"):
                    yield Button(plain("Run"), variant="primary", id="run")
                    yield Button(plain("Stop watching"), id="stop-watching")
                    yield Horizontal(id="views")
                yield Static(id="command-line")
                yield ResultView(id="result")
                yield ResultView(id="inner-result")
                yield RichLog(id="events", markup=False, wrap=True, max_lines=500)
        yield Footer()

    def on_mount(self) -> None:
        self.sub_title = self.flow.title
        self._fill_steps()
        self.show_step(self.step)

    def on_unmount(self) -> None:
        self._stop_watching.set()

    def action_back(self) -> None:
        self._stop_watching.set()
        self.app.pop_screen()

    def action_commands(self) -> None:
        self.app.push_screen(CommandsScreen(self.session))

    # --- the steps --------------------------------------------------------------------------

    def _fill_steps(self) -> None:
        steps = self.query_one("#steps", OptionList)
        listed = self.flow_run.steps()
        options = []
        for step in listed:
            mark = STEP_MARKS.get(self.flow_run.state(step), " ")
            options.append(Option(plain(f"{mark} {step.title}"), id=step.key))
        steps.set_options(options)
        keys = [step.key for step in listed]
        if self.step.key in keys:
            steps.highlighted = keys.index(self.step.key)

    @on(OptionList.OptionSelected, "#steps")
    def choose_step(self, event: OptionList.OptionSelected) -> None:
        self.show_step(self.flow.step(str(event.option.id)))

    def show_step(self, step: Step) -> None:
        self.step = step
        command = self.session.catalog.get(step.command) if step.command else None
        title = step.title
        if command is not None and command.needs_person == "always":
            title += "  (asks for your password or a code)"
        self.query_one("#step-title", Static).update(plain(title, style="bold"))
        self.query_one("#step-explain", Static).update(plain(step.explain))
        # A removed widget leaves after the next refresh: the new form gets an id of its own.
        self._form_number += 1
        holder = self.query_one("#form-holder", Vertical)
        holder.remove_children()
        holder.mount(ArgumentForm(self.flow_run.form(step), id=f"form-{self._form_number}"))
        views = self.query_one("#views", Horizontal)
        views.remove_children()
        views.mount_all(
            Button(plain(self.flow.step(key).title), name=key, classes="view") for key in step.views
        )
        self.query_one("#stop-watching", Button).display = False
        self.query_one("#run", Button).label = plain("Choose" if step.command is None else "Run")
        self._show_command_line()
        self._show_result(step)
        self.query_one("#inner-result", ResultView).show(None)

    def current_form(self) -> ArgumentForm:
        return self.query_one(f"#form-{self._form_number}", ArgumentForm)

    def _show_command_line(self, given: Mapping[str, Any] | None = None) -> None:
        line = self.flow_run.shown_command_line(self.step, given)
        missing = self.flow_run.missing(self.step, given)
        text = line
        if missing and not self.flow_run.form(self.step):
            text += "\nneeds first: " + ", ".join(missing)
        self.query_one("#command-line", Static).update(plain(text, style="dim"))

    def _show_result(self, step: Step) -> None:
        result = self.flow_run.results.get(step.key)
        columns = step.choose.columns if step.choose is not None else ()
        rows = self.flow_run.rows(step)
        heading = ""
        if result is not None and result.ok and step.choose is not None and step.choose.remember:
            heading = "Choose one (Enter):" if rows else ""
        self.query_one("#result", ResultView).show(
            result, heading=heading, rows=rows, columns=columns
        )
        if step.then is not None and step.then in self.flow_run.results:
            then_step = self.flow.step(step.then)
            self.query_one("#inner-result", ResultView).show(
                self.flow_run.results[step.then], heading=then_step.title
            )

    # --- running -----------------------------------------------------------------------------

    @on(Button.Pressed, "#run")
    def run_pressed(self) -> None:
        if self._command_running:
            return
        values = self.current_form().values()
        if self.step.confirm is not None:
            step = self.step

            def confirmed(answer: bool | None) -> None:
                if answer:
                    self._start(step, values)

            self.app.push_screen(ConfirmScreen(self.step.confirm), confirmed)
            return
        self._start(self.step, values)

    @on(Button.Pressed, ".view")
    def view_pressed(self, event: Button.Pressed) -> None:
        if self._command_running or event.button.name is None:
            return
        self._start(self.flow.step(event.button.name), {}, view=True)

    @on(Button.Pressed, "#stop-watching")
    def stop_pressed(self) -> None:
        self._stop_watching.set()

    def _start(self, step: Step, values: dict[str, Any], *, view: bool = False) -> None:
        missing = self.flow_run.missing(step, values)
        if missing:
            self.notify("Needs first: " + ", ".join(missing), severity="warning", markup=False)
            return
        self._command_running = True
        self.query_one("#run", Button).disabled = True
        if step.command is not None:
            self._log(f"$ {self.flow_run.shown_command_line(step, values)}")
        self._stop_watching.clear()
        self._run_step(step, values, view)

    @work(thread=True, exclusive=True, group="command")
    def _run_step(self, step: Step, values: dict[str, Any], view: bool) -> None:
        try:
            result = self.flow_run.run(
                step,
                values,
                person=self.app.person,
                listener=self._listener,  # type: ignore[attr-defined]
            )
            if step.watch is not None and self.flow_run.watching(step):
                self.app.call_from_thread(self._watching, True)
                result = self.flow_run.watch(
                    step, listener=self._listener, stopped=self._stop_watching.is_set
                )
        except Exception as error:  # a fault of the UI itself; the command's are results
            result = CommandResult((), 1, error={"code": "internal_error", "message": str(error)})
        self.app.call_from_thread(self._finished, step, result, view)

    def _listener(self, event: dict[str, Any]) -> None:
        line = presenting.event_line(event)
        if line is None:
            return
        # RuntimeError: the application is not running any more; the command ends unseen.
        with contextlib.suppress(RuntimeError):
            self.app.call_from_thread(self._log, line)

    def _log(self, line: str) -> None:
        self.query_one("#events", RichLog).write(plain(line))

    def _watching(self, watching: bool) -> None:
        self.query_one("#stop-watching", Button).display = watching
        if watching:
            self._log("watching the market check; you can leave and come back to it later")

    def _finished(self, step: Step, result: CommandResult, view: bool) -> None:
        self._command_running = False
        self.query_one("#run", Button).disabled = False
        self._watching(False)
        if view:
            self.query_one("#inner-result", ResultView).show(result, heading=step.title)
            return
        self.current_form().clear_secrets()
        if step.key != self.step.key:
            return
        self._fill_steps()
        self._show_result(step)
        if result.ok and step.command is None:
            self.show_step(step)
        if result.ok and not self.flow_run.watching(step):
            following = self.flow_run.next_step()
            if following is not None and following.key != step.key:
                self._log(f"next: {following.title}")

    @on(ResultView.Chosen, "#result")
    def row_chosen(self, event: ResultView.Chosen) -> None:
        self.flow_run.choose(self.step, event.row)
        chosen = ", ".join(
            f"{name} {presenting.text(self.flow_run.known.get(name))}"
            for name in (self.step.choose.remember if self.step.choose else {})
        )
        self._log(f"chosen: {chosen}")
        self._fill_steps()
        following = self.flow_run.next_step()
        if following is not None:
            self.show_step(following)


# --- every command -------------------------------------------------------------------------------


class CommandsScreen(Screen[None]):
    """Every command, grouped, with a search; Enter opens its form."""

    AUTO_FOCUS = "#search"
    BINDINGS = [Binding("escape", "app.pop_screen", "Back")]

    def __init__(self, session: Session):
        super().__init__()
        self.session = session

    def compose(self) -> ComposeResult:
        yield Header()
        with Vertical():
            yield Input(placeholder="Search commands", id="search")
            yield OptionList(id="commands")
            yield Static(id="command-help")
        yield Footer()

    def on_mount(self) -> None:
        self.sub_title = "All commands"
        self._fill("")

    @on(Input.Changed, "#search")
    def search(self, event: Input.Changed) -> None:
        self._fill(event.value)

    @on(Input.Submitted, "#search")
    def to_list(self) -> None:
        self.query_one("#commands", OptionList).focus()

    def _fill(self, text: str) -> None:
        options: list[Option | None] = []
        group = None
        for command in self.session.catalog.search(text):
            if command.group != group:
                group = command.group
                options.append(Option(plain(group, style="bold"), disabled=True))
            reason = NOT_IN_UI.get(command.path)
            prompt = f"  {command.path} — {command.help}"
            options.append(Option(plain(prompt), id=command.path, disabled=reason is not None))
        self.query_one("#commands", OptionList).set_options(options)

    @on(OptionList.OptionHighlighted, "#commands")
    def show_help(self, event: OptionList.OptionHighlighted) -> None:
        if event.option.id is None:
            return
        command = self.session.catalog.get(event.option.id)
        reason = NOT_IN_UI.get(command.path)
        lines = [f"epicstaff-plugin {command.path}", command.help]
        if reason:
            lines.append(f"Not run here: {reason}.")
        self.query_one("#command-help", Static).update(plain(lines))

    @on(OptionList.OptionSelected, "#commands")
    def open_command(self, event: OptionList.OptionSelected) -> None:
        if event.option.id is not None:
            command = self.session.catalog.get(event.option.id)
            self.app.push_screen(FlowScreen(self.session, single_command_flow(command)))


KNOWN_BY_ARGUMENT = {
    "source": "folder",
    "target": "folder",
    "spa_dir": "spa_dir",
    "key": "key",
    "plugin": "plugin",
    "release_id": "release",
    "action_id": "pending_action",
}
"""An argument a command form starts from what the UI knows, by the argument's name."""


def single_command_flow(command: Command) -> Flow:
    """A flow of one step: the command, every argument a person fills in on its form, starting
    from its default or from what the UI knows (`KNOWN_BY_ARGUMENT`)."""
    arguments = {}
    for argument in command.form_arguments():
        default: Fixed | Known | None = None
        if argument.name in KNOWN_BY_ARGUMENT:
            default = Known(KNOWN_BY_ARGUMENT[argument.name])
        elif argument.default is not None:
            default = Fixed(argument.default)
        arguments[argument.name] = Asked(default)
    step = Step(
        key="command",
        title=command.path,
        command=command.path,
        arguments=arguments,
        explain=command.help,
    )
    return Flow(
        key=f"command:{command.path}", title=command.path, summary=command.help, steps=(step,)
    )
