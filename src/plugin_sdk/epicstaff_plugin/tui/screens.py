"""The terminal UI's two screens: the start (the octopus, and signing in) and the main screen (a
menu pane and a work pane, lazygit style).

A command runs in a worker thread (`cli.invoke`); its progress events go to the log strip, and a
question it asks (a password, a code) is asked on the prompt line, masked, and waited for. A
masked answer goes to the command only: it is cleared at once, never logged or kept.
"""

import contextlib
import queue
import threading
from collections.abc import Callable
from dataclasses import replace
from typing import Any
from urllib.parse import urlsplit

from rich.text import Text
from textual import events, on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.css.scalar import ScalarOffset
from textual.screen import Screen
from textual.widgets import Input, Label, OptionList, Static
from textual.widgets.option_list import Option

from epicstaff_plugin.cli.human import shown_text
from epicstaff_plugin.cli.invoke import CommandResult
from epicstaff_plugin.cli.market_service.confirm import CODE_PROMPT, PASSWORD_PROMPT
from epicstaff_plugin.cli.market_service.profiles import market_origin
from epicstaff_plugin.tui import presenting
from epicstaff_plugin.tui.engine import lookup
from epicstaff_plugin.tui.session import Account, Session
from epicstaff_plugin.tui.widgets import (
    ACCENT,
    BACKGROUND,
    BODY,
    BORDER,
    DIM,
    ORANGE,
    RED,
    Octopus,
    plain,
)

MIN_WIDTH = 80
MIN_HEIGHT = 24
SPLASH_SECONDS = 1.0
BLINK_AFTER_SECONDS = 0.45
REVEAL_SECONDS = 0.45
FORM_LINES = 9
WAIT_SLICE_SECONDS = 0.2

APP_CSS = f"""
Screen {{ background: {BACKGROUND}; color: {BODY}; }}
* {{
    scrollbar-size-vertical: 1;
    scrollbar-size-horizontal: 0;
    scrollbar-color: {BORDER};
    scrollbar-color-hover: {BORDER};
    scrollbar-color-active: {ACCENT};
    scrollbar-background: {BACKGROUND};
    scrollbar-background-hover: {BACKGROUND};
    scrollbar-background-active: {BACKGROUND};
}}
"""
BASE_CSS = f"""
#too-small {{ width: 100%; height: 100%; content-align: center middle; color: {DIM}; display: none; }}
"""


def too_small(width: int, height: int) -> bool:
    return width < MIN_WIDTH or height < MIN_HEIGHT


# --- start: the octopus, then signing in ---------------------------------------------------------


class SignInPerson:
    """The person signing in: the password typed in the form answers the command's password
    question, and the code is asked in place of the password once the market wants one."""

    def __init__(self, screen: "StartScreen", password: str):
        self._screen = screen
        self._password: str | None = password
        self._closing = threading.Event()

    def answer(self, prompt: str, *, secret: bool) -> str | None:
        if prompt == PASSWORD_PROMPT and self._password is not None:
            password, self._password = self._password, None
            return password
        if prompt == CODE_PROMPT:
            return _wait(self._screen.app, self._closing, self._screen.ask_code)
        return None

    def show(self, text: str) -> None:
        return None

    def close(self) -> None:
        self._password = None
        self._closing.set()


class StartScreen(Screen[Account | None]):
    """The octopus while a kept sign-in is checked, then the main screen; or, with no valid
    sign-in, the octopus moving up and the sign-in fields under it."""

    CSS = (
        BASE_CSS
        + f"""
    StartScreen {{ align: center middle; }}
    #stage {{ width: 64; height: auto; align-horizontal: center; }}
    #stage > Octopus {{ margin: 0 19; }}
    #splash-note {{ width: 100%; height: 1; content-align: center middle; color: {DIM}; }}
    #sign-in {{ height: auto; width: 100%; margin-top: 1; }}
    .field {{ height: 1; width: 100%; }}
    .field > Label {{ width: 10; color: {DIM}; }}
    .field > Input {{ width: 1fr; height: 1; border: none; padding: 0; background: {BACKGROUND}; color: {BODY}; }}
    .field > Input:focus {{ border: none; background-tint: {BACKGROUND} 0%; }}
    .field > Input:focus > .input--cursor {{ background: {BODY}; color: {BACKGROUND}; }}
    .field:focus-within > Label {{ color: {ACCENT}; }}
    #history {{ height: auto; max-height: 6; border: none; padding: 0 0 0 10; background: {BACKGROUND}; display: none; }}
    #history > .option-list--option-highlighted {{ background: {ACCENT}; color: #ffffff; text-style: none; }}
    #sign-in-error {{ height: auto; color: {RED}; margin-top: 1; }}
    #sign-in-hint {{ height: 1; color: {DIM}; margin-top: 1; }}
    """
    )
    BINDINGS = [
        Binding("escape", "offline", "continue offline", show=False),
        Binding("down", "history", "history", show=False),
        Binding("ctrl+c", "app.quit", "quit", show=False, priority=True),
    ]

    def __init__(
        self,
        session: Session,
        *,
        signing_in: bool = False,
        prefill: dict[str, str] | None = None,
    ):
        super().__init__()
        self.session = session
        self.signing_in = signing_in
        """Opened from the main screen to sign in again: no splash, dismissed when done."""
        self._prefill = prefill
        """The market and e-mail to sign in again with (a kept sign-in that expired)."""
        self._decision: str | None = None
        self._skipped = False
        self._minimum_passed = False
        self._form_shown = False
        self._busy = False
        self._code_reply: Callable[[str | None], None] | None = None
        self._person: SignInPerson | None = None
        self._markets = session.state.markets()
        self._prefilled_market = ""

    def compose(self) -> ComposeResult:
        with Vertical(id="stage"):
            yield Octopus()
            yield Static(id="splash-note")
            with Vertical(id="sign-in"):
                with Horizontal(classes="field"):
                    yield Label(plain("Market"))
                    yield Input(id="market", compact=True)
                yield OptionList(id="history")
                with Horizontal(classes="field"):
                    yield Label(plain("Email"))
                    yield Input(id="email", compact=True)
                with Horizontal(classes="field", id="secret-field"):
                    yield Label(plain("Password"), id="secret-label")
                    yield Input(id="secret", password=True, compact=True)
                yield Static(id="sign-in-error")
                yield Static(id="sign-in-hint")
        yield Static(id="too-small")

    def on_mount(self) -> None:
        self.query_one("#sign-in").display = False
        self._resized(self.app.size.width, self.app.size.height)
        if self.signing_in:
            self._show_form(animate=False)
            return
        self.set_timer(BLINK_AFTER_SECONDS, self.query_one(Octopus).blink)
        self.set_timer(SPLASH_SECONDS, self._minimum)
        self.run_worker(self._check, thread=True, group="check")

    def on_resize(self, event: events.Resize) -> None:
        self._resized(event.size.width, event.size.height)

    def _resized(self, width: int, height: int) -> None:
        small = too_small(width, height)
        self.query_one("#stage").display = not small
        notice = self.query_one("#too-small", Static)
        notice.display = small
        notice.update(plain(f"enlarge the terminal to at least {MIN_WIDTH} x {MIN_HEIGHT}"))

    # --- the splash ---------------------------------------------------------------------------

    def _check(self) -> None:
        account = self.session.kept_account()
        if account is None:
            decision = "sign-in"
        else:
            self.app.call_from_thread(
                self.query_one("#splash-note", Static).update,
                plain(f"checking the sign-in at {presenting.text(account.market)}"),
            )
            result = self.session.check(account)
            if result.ok:
                account = replace(
                    account,
                    email=lookup(result.data, "account.email") or account.email,
                    role=lookup(result.data, "account.kind") or account.role,
                )
                self.session.signed_in(account)
                decision = "main"
            elif self.session.needs_sign_in(result):
                decision = "sign-in"
            else:
                # The market cannot say now: work with the kept sign-in; its panes say why.
                self.session.account = account
                decision = "main"
        with contextlib.suppress(RuntimeError):
            self.app.call_from_thread(self._decided, decision)

    def _decided(self, decision: str) -> None:
        self._decision = decision
        self._go()

    def _minimum(self) -> None:
        self._minimum_passed = True
        self._go()

    def on_key(self, event: events.Key) -> None:
        if self._form_shown:
            return
        event.stop()
        if event.key == "ctrl+c":
            self.app.exit(0)
            return
        self._skipped = True
        self._go()

    def _go(self) -> None:
        if self._form_shown or self._decision is None:
            return
        if not (self._minimum_passed or self._skipped):
            return
        if self._decision == "main":
            self._to_main()
        else:
            self._show_form(animate=not self._skipped)

    def _to_main(self) -> None:
        from epicstaff_plugin.tui.main import MainScreen

        if self.signing_in:
            self.dismiss(self.session.account)
        else:
            self.app.switch_screen(MainScreen(self.session))

    # --- the sign-in form -----------------------------------------------------------------------

    def _show_form(self, *, animate: bool) -> None:
        self._form_shown = True
        self.query_one("#splash-note", Static).update(plain(""))
        self.query_one("#splash-note").display = False
        form = self.query_one("#sign-in")
        form.display = True
        last = self._prefill or (self._markets[0] if self._markets else {})
        self._prefilled_market = last.get("url", "")
        self.query_one("#market", Input).value = self._prefilled_market
        self.query_one("#email", Input).value = last.get("email", "")
        self._hint()
        if self.session.problem:
            self._error(self.session.problem)
        first_empty = next(
            (
                field
                for field in ("#market", "#email", "#secret")
                if not self.query_one(field, Input).value
            ),
            "#secret",
        )
        self.query_one(first_empty, Input).focus()
        if animate:
            art = self.query_one(Octopus)
            art.styles.offset = (0, FORM_LINES // 2)
            form.styles.opacity = 0.0
            art.styles.animate(
                "offset", value=ScalarOffset.from_offset((0, 0)), duration=REVEAL_SECONDS
            )
            form.styles.animate("opacity", value=1.0, duration=REVEAL_SECONDS)

    def _hint(self) -> None:
        line = Text()
        for key, what in (
            ("enter", "sign in"),
            ("↓", "history"),
            ("tab", "next field"),
            ("esc", "offline" if not self.signing_in else "back"),
        ):
            if line:
                line.append("  ")
            line.append(key, style=f"bold {ACCENT}")
            line.append(f" {what}", style=DIM)
        self.query_one("#sign-in-hint", Static).update(line)

    def _error(self, text: str) -> None:
        self.query_one("#sign-in-error", Static).update(plain(text, style=RED))

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "history":
            return (
                self._form_shown
                and bool(self._markets)
                and self.query_one("#market", Input).has_focus
            )
        return True

    def action_history(self) -> None:
        self._fill_history("")
        history = self.query_one("#history", OptionList)
        history.display = True
        history.highlighted = 0
        history.focus()

    @on(Input.Changed, "#market")
    def _market_typed(self, event: Input.Changed) -> None:
        if not self._form_shown or not self.query_one("#market", Input).has_focus:
            return
        if event.value == self._prefilled_market:
            return  # filled in by the form, not typed: the history stays closed
        found = self._fill_history(event.value)
        self.query_one("#history").display = bool(found) and bool(event.value)

    def _fill_history(self, typed: str) -> list[dict[str, str]]:
        found = [entry for entry in self._markets if typed.lower() in entry["url"].lower()]
        options = []
        for entry in found:
            line = Text(presenting.text(urlsplit(entry["url"]).netloc or entry["url"]), style=BODY)
            if entry.get("email"):
                line.append(f" · {presenting.text(entry['email'])}", style=DIM)
            options.append(Option(line))
        self.query_one("#history", OptionList).set_options(options)
        self._shown_markets = found
        return found

    @on(OptionList.OptionSelected, "#history")
    def _market_chosen(self, event: OptionList.OptionSelected) -> None:
        entry = self._shown_markets[event.option_index]
        self.query_one("#market", Input).value = entry["url"]
        self.query_one("#email", Input).value = entry.get("email", "")
        self.query_one("#history").display = False
        self.query_one("#secret", Input).focus()

    def action_offline(self) -> None:
        if self._busy:
            if self._code_reply is not None:
                self._answer_code(None)
            return
        history = self.query_one("#history")
        if history.display:
            history.display = False
            self.query_one("#market", Input).focus()
            return
        if not self._form_shown:
            return
        if self.signing_in:
            self.dismiss(None)
        else:
            self.session.account = None
            from epicstaff_plugin.tui.main import MainScreen

            self.app.switch_screen(MainScreen(self.session))

    @on(Input.Submitted)
    def _submitted(self, event: Input.Submitted) -> None:
        event.stop()
        if self._code_reply is not None:
            field = self.query_one("#secret", Input)
            code, field.value = field.value, ""
            self._answer_code(code)
            return
        if self._busy:
            return
        for name in ("#market", "#email", "#secret"):
            field = self.query_one(name, Input)
            if not field.value.strip():
                field.focus()
                return
        self._sign_in()

    def _sign_in(self) -> None:
        try:
            origin = market_origin(self.query_one("#market", Input).value)
        except ValueError as error:
            self._error(f"market: {error}")
            self.query_one("#market", Input).focus()
            return
        email = self.query_one("#email", Input).value.strip()
        secret = self.query_one("#secret", Input)
        password, secret.value = secret.value, ""
        self._person = SignInPerson(self, password)
        del password
        self._busy = True
        self._error("")
        self.query_one("#sign-in-hint", Static).update(
            plain(f"signing in to {presenting.text(origin)}...", style=ORANGE)
        )
        person = self._person

        def work() -> None:
            profile = self.session.profile_for(origin, email)
            result = self.session.runner(
                ["market", "login", "--market", origin, "--email", email, "--profile", profile],
                person=person,
            )
            person.close()
            with contextlib.suppress(RuntimeError):
                self.app.call_from_thread(self._signed_in, origin, email, result)

        self.run_worker(work, thread=True, group="sign-in")

    def ask_code(self, reply: Callable[[str | None], None]) -> None:
        """The market wants a two-factor code: the Password line becomes a Code line."""
        self._code_reply = reply
        self.query_one("#secret-label", Label).update(plain("Code"))
        field = self.query_one("#secret", Input)
        field.value = ""
        field.focus()
        self.query_one("#sign-in-hint", Static).update(
            plain("enter the code from your authenticator app", style=ORANGE)
        )

    def _answer_code(self, code: str | None) -> None:
        reply, self._code_reply = self._code_reply, None
        self.query_one("#secret-label", Label).update(plain("Password"))
        if reply is not None:
            reply(code)

    def _signed_in(self, origin: str, email: str, result: CommandResult) -> None:
        self._busy = False
        self._person = None
        self._code_reply = None
        self.query_one("#secret-label", Label).update(plain("Password"))
        self._hint()
        if not result.ok:
            self._error(presenting.failure_lines(result)[0])
            self.query_one("#secret", Input).focus()
            return
        account = Account(
            origin,
            lookup(result.data, "profile") or "default",
            lookup(result.data, "account.email") or email,
            lookup(result.data, "role") or lookup(result.data, "account.kind"),
        )
        self.session.signed_in(account)
        self._to_main()

    def on_unmount(self) -> None:
        if self._person is not None:
            self._person.close()


# --- asking from a worker thread -------------------------------------------------------------------


def _wait(app: Any, closing: threading.Event, ask: Callable[[Callable[[Any], None]], None]) -> Any:
    """Ask on the application's thread and wait here for the answer; None once `closing` is set
    or the application has stopped."""
    answers: queue.Queue[Any] = queue.Queue(maxsize=1)

    def reply(answer: Any) -> None:
        # A second reply to the same question (a key pressed twice) is dropped.
        with contextlib.suppress(queue.Full):
            answers.put_nowait(answer)

    try:
        app.call_from_thread(ask, reply)
    except RuntimeError:
        return None
    while not closing.is_set():
        try:
            return answers.get(timeout=WAIT_SLICE_SECONDS)
        except queue.Empty:
            continue
    return None


class ScreenPerson:
    """The person a command asks (`market_service.confirm.Person`): on the main screen's prompt
    line, whichever screen is on top. Closing the application ends every wait with no answer,
    which stops the command; so does a question before the main screen exists."""

    def __init__(self, app: Any):
        self._app = app
        self._closing = threading.Event()
        self._main: Any = None

    def attach(self, main: Any) -> None:
        """The main screen, whose prompt line asks."""
        self._main = main

    def answer(self, prompt: str, *, secret: bool) -> str | None:
        main = self._main
        if main is None:
            return None
        return _wait(
            self._app, self._closing, lambda reply: main.person_answer(prompt, secret, reply)
        )

    def show(self, text: str) -> None:
        main = self._main
        if main is not None:
            _wait(self._app, self._closing, lambda reply: main.person_show(text, reply))

    def close(self) -> None:
        self._closing.set()


def shown_once(text: str) -> Text:
    """Text for the person's eyes only (a two-factor secret, recovery codes)."""
    shown = presenting.text(text) if "\n" not in text else shown_text(text)
    line = Text(shown + "\n\n", style=BODY)
    line.append("shown only now, and not kept by this tool", style=DIM)
    return line
