"""Commands the user talks to: over a bare shell (a real local sh), over a
terminal (a scripted one) and in the Console tab."""

from __future__ import annotations

import re
import threading
import time

import pytest

from nac_manager.config import AppConfig
from nac_manager.shell import hybrid_runner
from nac_manager.shell.command_runner import CommandRunner
from nac_manager.shell.hybrid_runner import HybridRunner
from nac_manager.shell.interactive import CommandInput
from nac_manager.transports.serial_uart import MockTransport
from nac_manager.transports.ssh_shell import SshShellTransport
from nac_manager.transports.tcp_shell import TcpShellTransport

from .conftest import settle
from .test_tcp_shell import nc  # noqa: F401
from .test_ws_shell import relay, wait_until  # noqa: F401


class Talk:
    """Runs a command in a thread, so that the test can be its user."""

    def __init__(self, runner, command: str) -> None:
        self.user = CommandInput()
        self.text = ""
        self.result = None
        self.error: Exception | None = None

        def run() -> None:
            try:
                self.result = runner.run_interactive(command, self._output, self.user)
            except Exception as e:
                self.error = e

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()

    def _output(self, text: str) -> None:
        self.text += text

    def sees(self, text: str) -> None:
        assert wait_until(lambda: text in self.text, 10), self.text

    def ends(self, timeout: float = 15):
        self.thread.join(timeout)
        assert not self.thread.is_alive(), self.text
        if self.error:
            raise self.error
        return self.result


@pytest.fixture
def bare(nc):  # noqa: F811
    t = TcpShellTransport(nc.address)
    t.open()
    runner = CommandRunner(t)
    assert runner.sync_prompt()
    yield runner
    t.close()


def test_a_question_is_shown_and_answered(bare):
    # No "(exit 3)": after the first answer MSYS blocks a subshell that closes the FIFO (Linux doesn't).
    talk = Talk(bare, "printf 'Install? [y/N] '; read -r a; echo got=$a; read -r b; echo \"then=$b.\"; f(){ return 3; }; f")
    talk.sees("Install? [y/N] ")
    talk.user.send_line("y es")
    talk.sees("got=y es\n")
    talk.user.send_line("")  # just Enter
    r = talk.ends()
    assert r.exit_code == 3 and not r.timed_out
    assert talk.text == "Install? [y/N] got=y es\nthen=.\n"
    assert bare.run("echo next").stdout == "next"


def test_the_shell_stays_the_same(bare):
    assert Talk(bare, "cd /; X=5 # a comment").ends().exit_code == 0
    assert bare.run("pwd; echo $X").stdout == "/\n5"
    talk = Talk(bare, "echo $X; pwd")
    talk.ends()
    assert talk.text == "5\n/\n"


def test_output_arrives_while_the_command_runs(bare):
    talk = Talk(bare, "echo one; read -r x; echo two")
    talk.sees("one\n")
    assert "two" not in talk.text and talk.thread.is_alive()
    talk.user.send_line("")
    talk.ends()
    assert talk.text == "one\ntwo\n"


def test_long_output_is_complete(bare):
    talk = Talk(bare, "i=0; while [ $i -lt 3000 ]; do echo line$i; i=$((i+1)); done")
    assert talk.ends(30).exit_code == 0
    assert talk.text == "".join(f"line{i}\n" for i in range(3000))


def test_end_of_input_without_a_terminal(bare):
    talk = Talk(bare, "echo go; cat; echo done")
    talk.sees("go")
    talk.user.send_line("hello")
    talk.sees("hello\n")
    talk.user.end_input()
    assert talk.ends().exit_code == 0
    assert talk.text == "go\nhello\ndone\n"
    assert bare.run("echo next").stdout == "next"


def test_stopping_a_command_without_a_terminal(bare):
    """The command goes, with its children and before its next step; what ran
    in the background before it stays."""
    bg = bare.run_background("sleep 60").stdout.split()[-1]
    # Some shells name the stopped command ("Terminated  sh -c '...'"), so the
    # text looked for must differ from the command's own.
    talk = Talk(bare, "sh -c 'echo go; sleep 60; echo went on $((40+2))'")
    talk.sees("go")
    talk.user.interrupt()
    r = talk.ends()
    assert r.exit_code not in (0, None) and not r.timed_out
    assert "went on 42" not in talk.text
    assert bare.run(f"kill -0 {bg} && echo alive; kill {bg}").stdout == "alive"


def test_a_command_that_cannot_be_stopped_is_left(bare):
    talk = Talk(bare, "echo go; while [ ! -e /tmp/nac_stop_$$ ]; do sleep 0.2; done; rm /tmp/nac_stop_$$")
    talk.sees("go")
    # the shell itself loops: only its children can be stopped
    talk.user.interrupt()
    talk.user.interrupt()
    r = talk.ends()
    assert r.timed_out and r.exit_code is None
    again = Talk(bare, "echo too early")
    assert again.ends().timed_out and again.text == ""


def test_the_syntax_check_does_not_run_the_command_on_busybox():
    """BusyBox 1.21 (the NAC) runs it with "sh -nc"; the sh of this PC doesn't,
    so running it here can't tell."""
    from nac_manager.shell.interactive import frame
    text = frame("reboot", "abc", has_terminal=False)
    assert "sh -nc" not in text and '| sh -n;' in text


@pytest.mark.parametrize("command", ["echo 'open", "if true", "echo )"])
def test_a_syntax_error_ends_only_the_command(bare, command):
    talk = Talk(bare, command)
    assert talk.ends().exit_code == 2
    assert talk.text  # the shell's message
    assert bare.run("echo next").stdout == "next"


def test_the_installer_line_fits_the_relay(relay):  # noqa: F811
    from nac_manager.transports.ws_shell import WsShellTransport
    t = WsShellTransport(relay.url)
    t.open()
    runner = CommandRunner(t)
    assert runner.sync_prompt()
    talk = Talk(runner, "read -r a; echo $a # cd /var/temp/NAC_UNCHAINED && sh install-all.sh 01 02 03 05 06")
    talk.user.send_line("ok")
    assert talk.ends().exit_code == 0 and talk.text == "ok\n"
    t.close()


def test_the_relay_shell_is_free_again_after_a_lost_connection(relay):  # noqa: F811
    from nac_manager.transports.ws_shell import WsShellTransport
    t = WsShellTransport(relay.url)
    t.open()
    runner = CommandRunner(t)
    assert runner.sync_prompt()
    talk = Talk(runner, "echo go; read -r a; echo \"[$a]\"")
    talk.sees("go")
    relay.drop()
    with pytest.raises(ConnectionError):
        talk.ends()
    t.open()
    assert runner.sync_prompt(timeout=8)
    assert runner.run("echo next").stdout == "next"
    t.close()


# --- a terminal ---

class FakeTerminal:
    """A NAC console: echoes, prompts, and drops the rest of a line on Ctrl+C.
    "ask" asks a question, "hang" waits, "comment" prints something like a prompt."""

    PROMPT = "\x1b[6nroot@nac:~# "

    def __init__(self, transport: MockTransport) -> None:
        self.t = transport
        self.typed: list[str] = []
        self.busy = ""
        self.nonce = ""
        self.rc = 0
        self._stop = threading.Event()
        threading.Thread(target=self._loop, daemon=True).start()

    def out(self, text: str) -> None:
        self.t.inject(text.replace("\n", "\r\n").encode())

    def end(self, rc: int) -> None:
        self.busy = ""
        self.out(f"\n__NACEND_{self.nonce}___{rc}\n" + self.PROMPT)

    def _loop(self) -> None:
        buf = ""
        while not self._stop.is_set():
            time.sleep(0.005)
            while self.t.written:
                buf += self.t.written.pop(0).decode()
            if "\x03" in buf:
                buf = buf.rsplit("\x03", 1)[1]
                if self.busy:
                    self.busy, self.rc = "", 130
                    self.out("^C\n" + self.PROMPT)
            while "\n" in buf:
                line, buf = buf.split("\n", 1)
                self.typed.append(line)
                self.out(line + "\n")
                self.line(line)

    def line(self, line: str) -> None:
        if self.busy:
            if self.busy == "ask":
                self.out(f"got={line}\n")
                self.end(0)
            elif self.busy == "comment" and line == "x":
                self.end(0)
            return
        if m := re.search(r"NACSTART_%s__\\n' (\w+); eval (.*); __nac_rc", line):
            self.nonce, command = m.groups()
            self.out(f"__NACSTART_{self.nonce}__\n")
            if command == "syntax":
                self.rc = 2
                self.out("sh: syntax error\n" + self.PROMPT)
                return
            self.busy = command
            self.out({"ask": "Sure? ", "hang": "go\n", "comment": "Number # "}[command])
        elif m := re.search(r"NACEND_%s___%d\\n' (\w+) \$\?", line):
            self.nonce = m[1]
            self.end(self.rc)

    def stop(self) -> None:
        self._stop.set()


@pytest.fixture
def terminal(mock_transport):
    term = FakeTerminal(mock_transport)
    yield term, CommandRunner(mock_transport)
    term.stop()


def test_an_answer_on_a_terminal(terminal):
    term, runner = terminal
    talk = Talk(runner, "ask")
    talk.sees("Sure? ")
    talk.user.send_line("y")
    assert talk.ends().exit_code == 0
    assert talk.text == "Sure? y\ngot=y\n"  # the terminal's own echo


def test_ctrl_c_on_a_terminal(terminal):
    term, runner = terminal
    talk = Talk(runner, "hang")
    talk.sees("go")
    talk.user.interrupt()
    assert talk.ends().exit_code == 130
    assert talk.text == "go\n^C\nroot@nac:~# \r"  # "\r": the prompt is wiped, the probe not shown
    assert "NAC" not in talk.text


def test_a_syntax_error_on_a_terminal_ends_the_command(terminal):
    term, runner = terminal
    talk = Talk(runner, "syntax")
    assert talk.ends().exit_code == 2 and "syntax error" in talk.text


def test_a_question_that_looks_like_a_prompt(terminal):
    term, runner = terminal
    talk = Talk(runner, "comment")
    time.sleep(3.5)  # taken for the shell, asked, no answer
    assert talk.thread.is_alive()
    talk.user.send_line("x")
    assert talk.ends().exit_code == 0


# --- SSH ---

def test_the_ssh_console_has_a_terminal():
    class Ssh:
        def argv(self, command):
            return ["ssh", "-p", "22", "root@nac", command]
    assert SshShellTransport(Ssh(), tty=True)._argv()[:2] == ["ssh", "-tt"]
    assert "-tt" not in SshShellTransport(Ssh())._argv()


def test_the_console_has_its_own_ssh_session(nc, monkeypatch):  # noqa: F811
    from .test_hybrid_runner import LocalSsh
    ssh = LocalSsh()
    monkeypatch.setattr(hybrid_runner, "NacSsh", lambda host, port, timeout=10.0: ssh)
    opened = []

    def console(_ssh):
        opened.append(TcpShellTransport(nc.address))
        return opened[-1]

    runner = HybridRunner(None, console_factory=console)
    runner.configure_ssh("nac", 2222)
    assert runner.probe()
    talk = Talk(runner, "cd /; echo go; read -r a")
    talk.sees("go")
    assert runner.run("echo meanwhile").stdout == "meanwhile"  # not held up
    talk.user.send_line("")
    assert talk.ends().exit_code == 0
    talk = Talk(runner, "pwd")
    talk.ends()
    assert talk.text == "/\n" and len(opened) == 1  # the same session
    runner.close()
    assert not opened[0].is_open()


# --- the Console tab ---

def test_a_line_is_shown_as_on_a_terminal():
    from nac_manager.tui.console import ConsoleScreen
    show = ConsoleScreen._visible
    assert [show(s) for s in ("a\r", "10%\r20%", "Q? \x03", "a\tb")] == ["a", "20%", "Q? ^C", "a\tb"]


async def test_console_tab(nc, tmp_path):  # noqa: F811
    from nac_manager.tui.app import NACManagerApp
    from textual.widgets import Input, RichLog, Static

    cfg = AppConfig()
    cfg.journal.path = str(tmp_path / "j.db")
    cfg.network.use_ssh = False
    cfg.relay.log_dir = ""
    app = NACManagerApp(cfg)
    async with app.run_test(size=(120, 40)) as pilot:
        assert app.manager.connect_tcp_shell(nc.address)
        await pilot.press("f2")
        inp = app.query_one("#console-input", Input)
        await settle(pilot, lambda: inp.has_focus)
        console = app.query_one("ConsoleScreen")
        partial = app.query_one("#console-partial", Static)

        def log() -> list[str]:
            return [strip.text.rstrip() for strip in app.query_one("#console-output", RichLog).lines]

        inp.value = "echo '[b]x[/b]'; printf 'Sure? '; read -r a; echo got=$a; sleep 60"
        await pilot.press("enter")
        await settle(pilot, lambda: "Sure?" in str(partial.render()), 15)
        assert "[b]x[/b]" in log()  # shown as it is, not as markup
        inp.value = "y"
        await pilot.press("enter")
        await settle(pilot, lambda: "got=y" in log(), 15)
        assert "Sure? y" in log() and console._user
        await pilot.press("ctrl+c")
        await settle(pilot, lambda: not console._user, 15)
        assert not console._user and app.is_running
        assert any(line.startswith("[Exit code:") for line in log())
        await pilot.press("up")
        assert inp.value.startswith("echo '[b]")  # answers aren't in the history
