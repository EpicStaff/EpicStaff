"""The terminal UI's application: its screens, its style, and the person a command asks.

Opened by the bare `epicstaff-plugin` (`launch`); imports Textual, so nothing outside this
package imports it.
"""

import queue
import threading
from pathlib import Path
from typing import Any

from textual.app import App
from textual.screen import Screen

from epicstaff_plugin.tui.screens import AnswerScreen, HomeScreen, ReadScreen
from epicstaff_plugin.tui.session import Session
from epicstaff_plugin.tui.state import StateFile, state_path

WAIT_SLICE_SECONDS = 0.2

CSS = """
Screen { layout: vertical; }
.section-title { margin: 1 0 0 1; text-style: bold; }
#status { padding: 1 2; border: round $primary; }
#flows { height: auto; margin: 0 1; }
#steps { width: 36; height: 100%; border-right: solid $primary; }
#panel { padding: 0 2; }
#step-title { margin-top: 1; }
#step-explain { color: $text-muted; }
#actions { height: auto; margin-top: 1; }
#actions Button { margin-right: 1; }
#views { height: auto; width: auto; }
#command-line { margin-top: 1; }
#result, #inner-result { margin-top: 1; }
#events { height: 10; margin-top: 1; border: round $panel; }
#commands { height: 1fr; }
#command-help { height: auto; padding: 0 1; color: $text-muted; }
.dialog { width: 70; height: auto; padding: 1 2; border: thick $primary; background: $surface; }
.dialog-title { text-style: bold; margin-bottom: 1; }
.dialog-help { color: $text-muted; margin-top: 1; }
.dialog-buttons { height: auto; margin-top: 1; }
.dialog-buttons Button { margin-right: 1; }
AnswerScreen, ReadScreen, ConfirmScreen { align: center middle; }
"""


class ScreenPerson:
    """The person a command asks (`market_service.confirm.Person`): a dialog on the screen.

    A command runs in a worker thread, so a question opens the dialog on the application's
    thread and the worker waits for the answer; closing the application ends every wait with
    no answer, which stops the command."""

    def __init__(self, app: App[Any]):
        self._app = app
        self._closing = threading.Event()

    def answer(self, prompt: str, *, secret: bool) -> str | None:
        return self._wait_for(AnswerScreen(prompt, secret=secret))

    def show(self, text: str) -> None:
        self._wait_for(ReadScreen(text))

    def close(self) -> None:
        self._closing.set()

    def _wait_for(self, screen: Screen[Any]) -> Any:
        answers: queue.Queue[Any] = queue.Queue(maxsize=1)
        try:
            self._app.call_from_thread(self._app.push_screen, screen, answers.put)
        except RuntimeError:
            # The application is not running any more.
            return None
        while not self._closing.is_set():
            try:
                return answers.get(timeout=WAIT_SLICE_SECONDS)
            except queue.Empty:
                continue
        return None


class PluginApp(App[int]):
    TITLE = "epicstaff-plugin"
    CSS = CSS

    def __init__(self, session: Session):
        super().__init__()
        self.session = session
        self.person = ScreenPerson(self)

    def get_default_screen(self) -> Screen[Any]:
        return HomeScreen(self.session)

    async def action_quit(self) -> None:
        self.person.close()
        self.exit(0)

    def on_unmount(self) -> None:
        self.person.close()


def run_app(current: Path | None = None) -> int:
    """Run the terminal UI for the folder it was opened in; its exit code."""
    session = Session(current or Path.cwd(), StateFile(state_path()))
    exit_code = PluginApp(session).run()
    return exit_code if isinstance(exit_code, int) else 0
