"""Interactive console tab with history: commands run for as long as they need,
their output shows as it arrives, and they can be answered and stopped."""

from __future__ import annotations

from rich.text import Text
from textual import work
from textual.actions import SkipAction
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import Input, RichLog, Static

from nac_manager.app import NACManager
from nac_manager.models import CommandResult
from nac_manager.nac_ssh import SshError
from nac_manager.shell.interactive import CommandInput
from nac_manager.tui.worker_errors import WorkerErrorMixin

IDLE_HINT = "Type a command and press Enter"
RUNNING_HINT = "Running: type an answer and press Enter (Ctrl+C stops it, Ctrl+D ends its input)"


class ConsoleScreen(WorkerErrorMixin, Vertical):
    DEFAULT_CSS = """
    ConsoleScreen #console-partial {
        height: auto;
        max-height: 5;
    }
    """

    # priority: the input field has its own Ctrl+C (copy) and Ctrl+D (delete)
    BINDINGS = [
        Binding("ctrl+c", "interrupt", "Stop the command", show=False, priority=True),
        Binding("ctrl+d", "end_input", "End of input", show=False, priority=True),
    ]

    def __init__(self, manager: NACManager) -> None:
        super().__init__()
        self.manager = manager
        self._history: list[str] = []
        self._history_idx = -1
        self._user: CommandInput | None = None
        self._echoes = True  # the NAC's terminal shows what is typed
        self._interrupted = False
        self._partial = ""  # the unfinished last line, e.g. a question

    def compose(self) -> ComposeResult:
        yield Static(
            "Interactive NAC console: commands run until they end, and you can answer their questions. "
            "Programmatic commands from other tabs are not mixed in.",
            classes="section-title",
        )
        yield RichLog(id="console-output", wrap=True, max_lines=2000)
        yield Static("", id="console-partial", markup=False)
        yield Input(placeholder=IDLE_HINT, id="console-input")

    def focus_input(self) -> None:
        self.query_one("#console-input", Input).focus()

    def _write(self, text: str, style: str = "") -> None:
        self.query_one("#console-output", RichLog).write(Text(text, style=style))

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id != "console-input":
            return
        text = event.value
        event.input.value = ""
        if self._user:  # an answer; just Enter is one too
            if not self._echoes:
                self._show_output(text + "\n")
            self._user.send_line(text)
            return

        cmd = text.strip()
        if not cmd:
            return
        self._history.append(cmd)
        self._history_idx = -1
        self._write(f"$ {cmd}", "bold cyan")

        runner = self.manager.runner
        if not self.manager.connected or not runner:
            self._write("Not connected", "red")
            return

        self._user = CommandInput()
        self._interrupted = False
        event.input.placeholder = RUNNING_HINT
        self._run_console_cmd(cmd, self._user)

    @work(thread=True, exit_on_error=False)
    def _run_console_cmd(self, cmd: str, user: CommandInput) -> None:
        call = self.app.call_from_thread
        result: CommandResult | None = None
        error = ""
        try:
            runner = self.manager.runner
            if runner:
                self._echoes = runner.channel == "ssh" or runner.transport.has_terminal
                result = runner.run_interactive(cmd, lambda text: call(self._show_output, text), user)
        except (ValueError, SshError) as e:  # too long for the connection; no session
            error = str(e)
        finally:
            if self.app.is_running:
                call(self._finished, result, error)

    def _show_output(self, text: str) -> None:
        *lines, self._partial = (self._partial + text).split("\n")
        for line in lines:
            self._write(self._visible(line))
        self.query_one("#console-partial", Static).update(self._visible(self._partial))

    @staticmethod
    def _visible(line: str) -> str:
        """*line* as a terminal shows it: a "\r" inside starts it again, and a
        control character (the UART echoes Ctrl+C as one) is "^" and a letter."""
        line = line.rstrip("\r").rsplit("\r", 1)[-1]
        return "".join(f"^{chr(ord(c) + 64)}" if c < " " and c != "\t" else c for c in line)

    def _finished(self, result: CommandResult | None, error: str) -> None:
        self._user = None
        # A "\r" at the very end wipes the line (the shell's prompt).
        if self._partial and not self._partial.endswith("\r"):
            self._write(self._visible(self._partial))
        self._partial = ""
        self.query_one("#console-partial", Static).update("")
        self.query_one("#console-input", Input).placeholder = IDLE_HINT
        if error:
            self._write(error, "red")
        elif result is None:
            self._write("[Connection lost]", "red")
        elif result.timed_out and self._interrupted:
            self._write("[No longer waiting. The command may still be running, and the connection "
                        "is busy until it ends.]", "yellow")
        elif result.timed_out:
            self._write("[The shell doesn't answer: an earlier command may still be running.]", "yellow")
        elif result.exit_code is None:
            self._write("[Session ended]", "yellow")
        elif result.exit_code != 0:
            self._write(f"[Exit code: {result.exit_code}]", "red")

    def _selected(self) -> bool:
        return bool(self.query_one("#console-input", Input).selected_text or self.screen.get_selected_text())

    def action_interrupt(self) -> None:
        if not self._user or self._selected():
            raise SkipAction()  # copy, as everywhere else
        self._user.interrupt()
        if not self._echoes and not self._interrupted:
            self._write("[Stopping... Press Ctrl+C again to stop waiting for it.]", "yellow")
        self._interrupted = True

    def action_end_input(self) -> None:
        if not self._user or self.query_one("#console-input", Input).value:
            raise SkipAction()
        self._user.end_input()

    def on_key(self, event) -> None:
        inp = self.query_one("#console-input", Input)
        if not inp.has_focus:
            return
        if event.key == "up" and self._history:
            if self._history_idx == -1:
                self._history_idx = len(self._history) - 1
            elif self._history_idx > 0:
                self._history_idx -= 1
            inp.value = self._history[self._history_idx]
            event.prevent_default()
        elif event.key == "down" and self._history:
            if self._history_idx >= 0:
                self._history_idx += 1
                if self._history_idx >= len(self._history):
                    self._history_idx = -1
                    inp.value = ""
                else:
                    inp.value = self._history[self._history_idx]
            event.prevent_default()
