"""Browser: set the start page (URL_PSA). The URL checks, the shell command (the
DiagnosisSession activate/write/restore dance, under sh with a fake dbus-send and a
fake nac-urlpsa), the result parsing, the action and the task."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from nac_manager import brw_startpage
from nac_manager.models import ActionStatus, CommandResult, JournalEntry

SH = shutil.which("sh")

# Answers like the NAC's NodeStateManager over dbus-send, keeping the DiagnosisSession
# state in $FAKE_DIR/state. SetSessionState to 2 (Active) fails if FAKE_ACT_FAIL is set.
FAKE_DBUS_SEND = r"""#!/bin/sh
echo "$*" >> "$FAKE_DIR/calls"
sf="$FAKE_DIR/state"; [ -f "$sf" ] || echo 1 > "$sf"
new=
for a in "$@"; do case "$a" in int32:*) new=$(printf '%s' "$a" | cut -d: -f2) ;; esac; done
case "$*" in
  *GetSessionState*)
    echo "method return"; echo "   int32 $(cat "$sf")"; echo "   int32 1" ;;
  *SetSessionState*)
    if [ "$new" = 2 ] && [ -n "$FAKE_ACT_FAIL" ]; then echo "method return"; echo "   int32 5"; exit 0; fi
    echo "$new" > "$sf"; echo "method return"; echo "   int32 1" ;;
  *) exit 1 ;;
esac
"""

# Stands in for nac-urlpsa: -w writes only while the session is Active (state 2),
# like the secured store; a bare call reads the stored value back.
FAKE_URLPSA = r"""#!/bin/sh
echo "$*" >> "$FAKE_DIR/urlpsa_calls"
sf="$FAKE_DIR/state"; uf="$FAKE_DIR/url"
mode=read; url=
while [ $# -gt 0 ]; do
  case "$1" in
    -w) mode=write; url="$2"; shift 2 ;;
    -a) shift 2 ;;
    *) shift ;;
  esac
done
if [ "$mode" = write ]; then
  if [ "$(cat "$sf" 2>/dev/null)" != 2 ]; then echo "URLPSA_ERROR=pclKeyWriteData failed: -9"; exit 1; fi
  printf '%s' "$url" > "$uf"; echo "URLPSA_WROTE=100"; exit 0
fi
u=$(cat "$uf" 2>/dev/null); [ -n "$u" ] || u="file:///usr/share/brw/local/index.html"
case "$u" in "file:///usr/share/brw/local/index.html") k=factory ;; *) k=other ;; esac
echo "URLPSA_KIND=$k"; echo "URLPSA_URL=$u"
"""


def test_check_url():
    assert brw_startpage.check_url("https://example.com") == ""
    assert brw_startpage.check_url("file:///usr/share/brw/local/index.html") == ""
    assert "missing" in brw_startpage.check_url("  ")
    assert "one line" in brw_startpage.check_url("http://a\nb")
    assert "scheme" in brw_startpage.check_url("example.com")
    assert "too long" in brw_startpage.check_url("http://e.x/" + "a" * 100)
    assert "ASCII" in brw_startpage.check_url("http://e.x/\xe9")  # a non-ASCII byte


def _run(tmp_path: Path, url: str, act_fail: bool = False) -> str:
    dbus = tmp_path / "dbus-send"
    dbus.write_text(FAKE_DBUS_SEND, newline="\n"); dbus.chmod(0o755)
    urlpsa = tmp_path / "nac-urlpsa"
    urlpsa.write_text(FAKE_URLPSA, newline="\n"); urlpsa.chmod(0o755)
    brw_startpage.URLPSA_BIN = urlpsa.as_posix()  # the command uses the module global
    env = dict(os.environ, FAKE_DIR=tmp_path.as_posix(),
               PATH=tmp_path.as_posix() + os.pathsep + os.environ.get("PATH", ""))
    if act_fail:
        env["FAKE_ACT_FAIL"] = "1"
    return subprocess.run([SH, "-c", brw_startpage.write_command(url)], capture_output=True,
                          text=True, env=env, timeout=30).stdout


@pytest.mark.skipif(not SH, reason="no POSIX sh")
def test_write_dance_activates_writes_and_restores(tmp_path):
    url = "data:text/html,<p>it's a \"test\" & $HOME \x60x\x60 100%</p>"
    out = _run(tmp_path, url)
    res = brw_startpage.parse_write(out)
    assert res.error == "" and res.wrote == brw_startpage.FIELD_BYTES
    assert res.activated and res.restored and res.session_was == 1
    assert res.url_after == url  # nothing expanded by the shell
    assert (tmp_path / "url").read_text() == url
    assert (tmp_path / "state").read_text().strip() == "1"  # session put back
    # the session was made Active before the write and restored after it
    calls = (tmp_path / "calls").read_text().splitlines()
    acts = [i for i, c in enumerate(calls) if "SetSessionState" in c and "int32:2" in c]
    rests = [i for i, c in enumerate(calls) if "SetSessionState" in c and "int32:1" in c]
    assert acts and rests and acts[0] < rests[-1]


@pytest.mark.skipif(not SH, reason="no POSIX sh")
def test_write_refused_when_session_cannot_be_activated(tmp_path):
    out = _run(tmp_path, "http://example.com/x", act_fail=True)
    res = brw_startpage.parse_write(out)
    assert not res.activated and res.error
    assert not (tmp_path / "url").exists()      # nothing written
    assert (tmp_path / "state").read_text().strip() == "1"  # still restored


class _Runner:
    def __init__(self, stdout: str) -> None:
        self.stdout = stdout

    def run(self, command, timeout=10.0):
        return CommandResult(command=command, exit_code=0, stdout=self.stdout)


def _apply(stdout: str, url: str = "http://example.com/x") -> JournalEntry:
    from nac_manager.actions.browser import SetStartPage
    return SetStartPage(_Runner(stdout)).apply(JournalEntry(), url=url)  # type: ignore[arg-type]


def test_action_results():
    ok = ("SP_SESSION_WAS=1\nSP_ACTIVATE=1\nURLPSA_WROTE=100\nSP_RESTORE=1\n"
          "URLPSA_KIND=other\nURLPSA_URL=http://example.com/x\n")
    j = _apply(ok)
    assert j.status == ActionStatus.VERIFIED and j.after_state["start page"] == "http://example.com/x"

    mismatch = ok.replace("http://example.com/x\n", "http://example.com/OTHER\n")
    j = _apply(mismatch)
    assert j.status == ActionStatus.PARTIALLY_APPLIED

    refused = "SP_SESSION_WAS=1\nSP_ACTIVATE=1\nURLPSA_ERROR=pclKeyWriteData failed: -9\nSP_RESTORE=1\n"
    j = _apply(refused)
    assert j.status == ActionStatus.FAILED and "-9" in j.error

    not_restored = ok.replace("SP_RESTORE=1", "SP_RESTORE=5")
    j = _apply(not_restored)
    assert j.status == ActionStatus.PARTIALLY_APPLIED and "restored" in j.error

    bad = _apply("", url="not-a-url")
    assert bad.status == ActionStatus.FAILED and "scheme" in bad.error


def test_task_is_wired():
    import nac_manager.app  # noqa: F401  registers the actions
    from nac_manager.tasks import coerce_values, get_task

    task = get_task("browser_set_start_page")
    assert task.category == "Custom" and task.steps[0].action_id == "browser_set_start_page"
    _values, errors = coerce_values(task, {"url": "example.com"})
    assert "url" in errors  # no scheme
    values, errors = coerce_values(task, {"url": "http://example.com/x"})
    assert errors == {}
    plan = task.plans(values, None)[0][1]  # type: ignore[arg-type]
    assert any("http://example.com/x" in c for c in plan.nac_commands)


def test_read_current_start_page():
    import sys
    sys.path.insert(0, "nac")  # tasks.py imports nac_payload (in nac/)
    from nac_manager import tasks

    def run(out):
        return _Runner(out)

    assert "factory" in tasks._read_start_page(run(
        "URLPSA_KIND=factory\nURLPSA_URL=file:///usr/share/brw/local/index.html\n"))
    assert tasks._read_start_page(run("URLPSA_KIND=other\nURLPSA_URL=http://x.y/z\n")) \
        == "Current start page: http://x.y/z"
    with pytest.raises(ValueError, match="-36"):
        tasks._read_start_page(run("URLPSA_ERROR=pclInitLibrary failed: -36\n"))
    with pytest.raises(ValueError, match="App service"):
        tasks._read_start_page(run("sh: /Data/mnt-wt/custom/bin/nac-urlpsa: not found\n"))
