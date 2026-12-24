"""A command the user talks to: output as it arrives, typed answers, Ctrl+C and
Ctrl+D, and no time limit (the Console tab; see CommandRunner.run_interactive).

Framed with nonce markers like every other command, so the shell itself (its
directory, its variables) stays the same from one command to the next.

On a terminal (the UART, an SSH session with a pty) the command reads the
terminal, and Ctrl+C and Ctrl+D are the usual characters. The shell then drops
the rest of the command line, the end marker included, so its prompt is
recognised and asked for the marker again.

A bare shell (relay, TCP) has no terminal, and its input is also where our next
commands come from. A small loop on the NAC, the pump, reads that input while
the command runs and passes the lines on through a FIFO. Lines of its own
(PUMP_*) make it end the command's input, stop the command, or quit. To the
shell itself those lines are comments of the no-op ":", so one that arrives too
late does nothing.
"""

from __future__ import annotations

import codecs
import queue
import re
import time
from typing import Callable

from nac_manager.models import CommandResult
from nac_manager.shell.quoting import shell_quote
from nac_manager.transports.base import Transport

PUMP_EOF = ": __NACD"
PUMP_INTERRUPT = ": __NACI"
PUMP_QUIT = ": __NACQ"

START_TIMEOUT = 10.0  # for the shell to take the command at all
PROMPT_QUIET = 0.5  # a prompt followed by this much silence is the shell's
PROBE_TIMEOUT = 2.0
HOLD = 0.2  # how long the possible beginning of a marker is held back

_ESCAPES = re.compile(rb"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07|\x1b[()][A-Z0-9]|\x1b[=>]")
_PROMPT = re.compile(r"[#$] $")
# What may go on in the next chunk: a line end, an escape sequence, a marker.
_UNFINISHED = re.compile(
    rb"(?:\r?\n?__NACEND_[0-9a-f_]*\r?|\r?\n?_{1,2}[NACED]*_?|\r?\n|\r|\x1b(?:\[[0-9;?]*|\][^\x07]*|[()])?)\Z")

# Stops ($1 = the shell) all that runs below it, except the pump itself ($p) and
# what ran before the command ($__nac_o). Each process is halted while its
# children are looked up, so a script can't go on to its next step meanwhile.
_PUMP = (
    "read p _ </proc/self/stat; "
    'k(){ for s in $(grep -l "^PPid:.$1\\$" /proc/[0-9]*/status 2>/dev/null); do '
    's=${s#/proc/}; s=${s%/*}; case "$p $__nac_o" in "$s "*|*/$s/*) continue;; esac; '
    "kill -STOP $s; (k $s); kill $s; kill -CONT $s; done; }; "
    "trap '' PIPE; "
    'while IFS= read -r l; do case "$l" in '
    f'"{PUMP_EOF}") exec >/dev/null;; '
    f'"{PUMP_INTERRUPT}") kill -0 $$ || exit; k $$;; '
    f'"{PUMP_QUIT}") exit;; '
    "*) printf '%s\\n' \"$l\";; esac; done"
)


class CommandInput:
    """What the user does while a command runs. Called from any thread."""

    def __init__(self) -> None:
        self._events: queue.SimpleQueue[tuple[str, str]] = queue.SimpleQueue()

    def send_line(self, text: str) -> None:
        self._events.put(("line", text))

    def interrupt(self) -> None:
        """Ctrl+C. Without a terminal a second one gives up waiting."""
        self._events.put(("interrupt", ""))

    def end_input(self) -> None:
        """Ctrl+D."""
        self._events.put(("eof", ""))

    def next(self) -> tuple[str, str] | None:
        try:
            return self._events.get_nowait()
        except queue.Empty:
            return None


def frame(command: str, nonce: str, has_terminal: bool) -> str:
    """The line(s) that run *command*. It is passed to eval as one word, so that
    an unclosed quote or a comment can't swallow the end marker."""
    start = f"printf '__NACSTART_%s__\\n' {nonce}"
    end = f"printf '\\n__NACEND_%s___%d\\n' {nonce}"
    if has_terminal:
        return f'{start}; eval {shell_quote(command)}; __nac_rc=$?; {end} "$__nac_rc"\n'
    return (
        "exec 3<&0; __nac_f=/tmp/.nac$$; rm -f $__nac_f; mkfifo $__nac_f; "
        '__nac_o=$(grep -l "^PPid:.$$\\$" /proc/[0-9]*/status 2>/dev/null); '
        f"( {_PUMP} ) <&3 >$__nac_f 2>/dev/null & __nac_p=$!; "
        f"__nac_c={shell_quote(command)}; {start}; "
        # A syntax error would end the shell itself, so look for one first. Not
        # with "sh -nc": the NAC's BusyBox ignores -n there and runs the command.
        # The marker comes before the FIFO is closed: MSYS (the tests) blocks
        # there until the pump, which waits for our answer to the marker, ends.
        '{ if printf "%s\\n" "$__nac_c" | sh -n; then eval "$__nac_c"; else (exit 2); fi; '
        f'__nac_rc=$?; {end} "$__nac_rc"; }} <$__nac_f 3<&-; '
        f"wait $__nac_p; rm -f $__nac_f; exec 3<&-; printf '__NACGONE_%s__\\n' {nonce}\n"
    )


class InteractiveCommand:
    def __init__(self, transport: Transport, command: str, nonce: str,
                 on_output: Callable[[str], None], user: CommandInput) -> None:
        self._t = transport
        self._command = command
        self._nonce = nonce
        self._on_output = on_output
        self._user = user
        self._terminal = getattr(transport, "has_terminal", True)
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._line = ""  # the last, unfinished line of the output so far

    def _emit(self, data: bytes) -> None:
        text = self._decoder.decode(_ESCAPES.sub(b"", data)).replace("\r\n", "\n")
        if text:
            self._line = (self._line + text).rsplit("\n", 1)[-1][-500:]
            self._on_output(text)

    def _send(self, line: str) -> None:
        self._t.write(f"{line}\n".encode())

    def run(self, framed: bytes) -> CommandResult:
        begin = time.monotonic()

        def result(exit_code: int | None, timed_out: bool = False) -> CommandResult:
            return CommandResult(command=self._command, exit_code=exit_code, stdout="",
                                 duration=time.monotonic() - begin, timed_out=timed_out)

        start = re.compile(rb"__NACSTART_%s__\r?\n" % self._nonce.encode())
        marker = f"__NACEND_{self._nonce}___".encode()
        end = re.compile(rb"(?:\r?\n)?%s(\d+)\r?\n" % marker)

        self._t.write(framed)
        buf = b""
        started = False
        interrupted = False  # without a terminal
        input_ended = False
        probed_at = 0.0  # the shell was asked for the end marker
        may_probe = True
        last_data = time.monotonic()

        while True:
            chunk = self._t.read(4096, timeout=0.05)
            now = time.monotonic()
            if chunk:
                last_data = now
                buf += chunk
            elif not self._t.is_open():
                self._emit(buf if started else b"")
                return result(None)  # e.g. "exit" in an SSH session

            if not started:
                m = start.search(buf)
                if not m:
                    if now - begin > START_TIMEOUT:
                        self._t.write(b"\x03" if self._terminal else f"{PUMP_QUIT}\n".encode())
                        return result(None, timed_out=True)
                    if not chunk:
                        time.sleep(0.01)
                    continue
                started = True
                buf = buf[m.end():]

            m = end.search(buf)
            if m:
                if probed_at:
                    self._on_output("\r")  # wipes the shell's prompt; buf holds the probe's echo
                else:
                    self._emit(buf[:m.start()])
                if not self._terminal:
                    self._send(PUMP_QUIT)
                    self._t.read_until(f"__NACGONE_{self._nonce}__\n".encode(), timeout=5.0)
                return result(int(m.group(1)))

            if probed_at and now - probed_at > PROBE_TIMEOUT:
                probed_at, may_probe = 0.0, False  # not the shell's prompt after all
            if not probed_at and buf:
                tail = _UNFINISHED.search(buf)
                cut = tail.start() if tail else len(buf)
                if tail and marker not in tail.group() and now - last_data > HOLD:
                    cut = len(buf)
                data, buf = buf[:cut], buf[cut:]
                self._emit(data)

            event = self._user.next()
            if event:
                kind, text = event
                may_probe = True
                if kind == "line":
                    if self._terminal or not input_ended:
                        self._send(text)
                elif kind == "eof":
                    if self._terminal:
                        self._t.write(b"\x04")
                    elif not input_ended:
                        input_ended = True
                        self._send(PUMP_EOF)
                elif self._terminal:
                    self._t.write(b"\x03")
                elif interrupted:
                    self._send(PUMP_QUIT)
                    return result(None, timed_out=True)
                else:
                    interrupted = True
                    self._send(PUMP_INTERRUPT)
                last_data = now
            elif (self._terminal and may_probe and not probed_at and not buf
                  and now - last_data > PROMPT_QUIET and _PROMPT.search(self._line)):
                probed_at = now
                self._send(f"printf '\\n__NACEND_%s___%d\\n' {self._nonce} $?")
            elif not chunk:
                time.sleep(0.01)
