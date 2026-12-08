"""The terminal UI's application: it opens on the start screen (the octopus, signing in) and
goes on to the main screen.

Opened by the bare `epicstaff-plugin` (`launch`); imports Textual, so nothing outside this
package imports it.
"""

import threading
from pathlib import Path

from textual.app import App

from epicstaff_plugin.tui.screens import APP_CSS, ScreenPerson, StartScreen
from epicstaff_plugin.tui.session import Session
from epicstaff_plugin.tui.state import StateFile, state_path


class PluginApp(App[int]):
    TITLE = "epicstaff-plugin"
    ENABLE_COMMAND_PALETTE = False
    CSS = APP_CSS

    def __init__(self, session: Session):
        super().__init__()
        self.session = session
        self.person = ScreenPerson(self)
        self.closing = threading.Event()
        """Set on quitting: every wait of a command or a watch ends at once."""

    def on_mount(self) -> None:
        # Pushed over the default screen, so it can be switched for the main screen.
        self.push_screen(StartScreen(self.session))

    def action_quit_now(self) -> None:
        self.closing.set()
        self.person.close()
        self.exit(0)

    async def action_quit(self) -> None:
        self.action_quit_now()

    def on_unmount(self) -> None:
        self.closing.set()
        self.person.close()


def run_app(current: Path | None = None) -> int:
    """Run the terminal UI for the folder it was opened in; its exit code."""
    session = Session(current or Path.cwd(), StateFile(state_path()))
    exit_code = PluginApp(session).run()
    return exit_code if isinstance(exit_code, int) else 0
