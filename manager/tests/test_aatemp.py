"""The outside temperature over Android Auto (nac/apps/aatemp): start.d/67-aatemp.sh's functions,
run for real in a local sh."""

from __future__ import annotations

import re
import shutil
import struct
import subprocess

import pytest

import nac_payload as payload
from nac_manager import aatemp as at
from nac_manager import remote_files as rf
from nac_manager import usbupdate as uu

SH = shutil.which("sh")
needs_sh = pytest.mark.skipif(not SH, reason="no POSIX sh")
APP = payload.NAC / "apps/aatemp"
SCRIPT = (APP / "start.d/67-aatemp.sh").read_text(encoding="utf-8")
COLUMN = (APP / "share/aatemp/column.qml").read_bytes().decode()

WINDOW = """import QtQuick 2.0
import UiKit 1.0
import AAutoApi 1.0

FullscreenContentScreen {
    id: root

    backgroundImage: AAutoApi.renderingHandled && !AAutoApi.firstUserExperienceEnabled ? "" : "x"

    Item {
        id: globalcontainer

        Item {
            id: view
        }
    }
}
"""


def run(tmp_path, commands: str, stdin: str = "") -> list[str]:
    functions = SCRIPT[:SCRIPT.index("\ncase $1 in\n--feed)")]
    script = tmp_path / "t.sh"
    script.write_text(f"{functions}\nCONF=conf\nR=.\nNOW=now\n{commands}\n", encoding="utf-8", newline="\n")
    r = subprocess.run([SH, script.name], cwd=tmp_path, input=stdin.encode(), capture_output=True, timeout=60)
    assert not r.stderr, r.stderr
    return r.stdout.decode("utf-8").splitlines()


@needs_sh
def test_temperature_as_the_nac_shows_it(tmp_path):
    cases = [("-175 0 1", "-17|C|1"), ("-5 0 1", "0|C|1"), ("0 0 1", "0|C|1"), ("35 0 0", "4|C|0"),
             ("215 0 0", "22|C|0"), ("5 1 1", "1|F|1"), ("680 1 0", "68|F|0")]
    assert run(tmp_path, "\n".join(f"show {given}" for given, _ in cases)) == [want for _, want in cases]
    # byte 6 is the filtered one, byte 5 the fallback, FF: the car sends none
    assert run(tmp_path, "celsius 88000000002D2D00; celsius 880000000050FF00; celsius 8800000000FFFF00; celsius ''") \
        == ["-175", "0"]


def nac_bytes(tenths: int, unit: int, ice: int) -> bytes:
    return bytes(6) + bytes([ice]) + bytes(29) + struct.pack("<iii", unit, 2, tenths)


@needs_sh
def test_the_nacs_own_values_only_when_they_fit_the_cars(tmp_path):
    def own(celsius: int, data: bytes) -> list[str]:
        return run(tmp_path, f"own {celsius} '{' '.join(map(str, data))}'")
    assert own(-175, nac_bytes(-175, 0, 1)) == ["-175 0 1"]
    assert own(-175, nac_bytes(5, 1, 1)) == ["5 1 1"]  # the NAC is set to Fahrenheit
    assert own(200, nac_bytes(680, 1, 0)) == ["680 1 0"]
    for celsius, data in [(-175, nac_bytes(-175, 1, 1)), (200, nac_bytes(0, 0, 0)), (200, nac_bytes(200, 7, 0)),
                          (200, nac_bytes(200, 0, 9)), (200, nac_bytes(200, 0, 0)[:40]), (200, b"")]:
        assert own(celsius, data) == []


@needs_sh
def test_finds_the_nacs_shared_memory(tmp_path):
    proc = tmp_path / "proc"
    (proc / "sysvipc").mkdir(parents=True)
    (proc / "77").mkdir()
    (proc / "sysvipc/shm").write_text("  key shmid perms size\n 5 65538 666 196 0\n 1359821196 98307 600 1420 1982\n",
                                      newline="\n")
    (proc / "77/maps").write_text("00001000-00002000 rw-s 00000000 00:04 32769      /SYSV510d1b0b (deleted)\n"
                                  "00003000-00004000 rw-s 00000000 00:04 98307      /SYSV510d398c (deleted)\n", newline="\n")
    (proc / "77/mem").write_bytes(bytes(0x3000 + 0x540) + nac_bytes(-175, 0, 1) + bytes(100))
    stubs = "PROC=proc\npidof() { echo 77 78; }\nhexdump() { od -An -v -tu1; }\n"
    assert run(tmp_path, stubs + 'own -175 "$(echo $(block))"; OWN_SIZE=9; own -175 "$(block)"') == ["-175 0 1"]


@needs_sh
def test_frame_from_the_app_services_reply(tmp_path):
    head = '~{"ok":true,"data":{"seq":5326,"snapshot":true,"frames":[["0E6","00000000008E8059",45],'
    assert run(tmp_path, "frame", head + '["0F6","88000000002D2D00",66],["120","7C",3]]}}') == ["88000000002D2D00"]
    assert run(tmp_path, "frame", head + '["0F6","88000000002D2D00",5001]]}}') == []  # the car is off
    assert run(tmp_path, "frame", head + ']}}') == []
    assert run(tmp_path, "frame") == []


def test_request_has_its_length_in_the_frame_header():
    octal, text = re.search(r"printf '\\201\\(\d{3})\\000\\000\\000\\000%s' '([^']+)'", SCRIPT).groups()
    assert int(octal, 8) == 0x80 | len(text) and len(text) < 126


@needs_sh
def test_settings(tmp_path):
    (tmp_path / "conf").write_bytes(b"ENABLED=0 # off\nX = 1440\nY=9999\nX=100  # last one\n")
    assert run(tmp_path, "conf ENABLED 0 1; conf X 0 1900; conf Y 0 700") == ["0", "100", "0"]
    (tmp_path / "conf").unlink()
    assert run(tmp_path, "conf ENABLED 0 1") == ["0"]


def test_shipped_settings_agree():
    """The manager, the shipped file, the settings page, the script and the QML."""
    assert (APP / "etc/aatemp.conf").read_bytes() == at.render_conf(at.AatempSettings())
    page = (APP / "share/aatemp/settings").read_text(encoding="utf-8")
    rows = {k: (kind, span, int(default)) for k, kind, span, default in
            re.findall(r"^([A-Z]+) +(bool|int) +(\S+) +(\d+)", page, re.M)}
    assert rows == {k: ("bool", "-", 0) if k in at.SWITCHES else ("int", f"0..{at.LIMITS[k]}", 0) for k in at.KEYS}
    used = {(k, int(d), int(top)) for k, d, top in re.findall(r"\$\(conf ([A-Z]+) (\d+) (\d+)\)", SCRIPT)}
    assert used == {(k, 0, at.LIMITS[k]) for k in at.KEYS}
    assert "var max = { ENABLED: 1, X: 1900, Y: 700 }" in COLUMN and f'"file://{at.CONF}"' in COLUMN


def test_settings_file():
    s = at.AatempSettings(ENABLED=1, X=1500, Y=20)
    assert at.parse_conf(at.render_conf(s).decode()) == s and not s.errors()
    assert at.parse_conf("ENABLED=yes\nX=9\nX=9999 # too much\nY = 5\n") == at.AatempSettings(Y=5)
    assert at.AatempSettings(ENABLED=2, X=-1, Y=701).errors() == {"ENABLED": "0 or 1", "X": "0 to 1900", "Y": "0 to 700"}


def test_column_item_gives_what_the_column_uses():
    """64-aafs.sh reads these of the item it makes from column.qml."""
    left = re.search(r"(?s)^COL_LEFT='(.*?)'$", rf.read("/Data/mnt-wt/custom/start.d/64-aafs.sh").decode(), re.M)[1]
    for name in set(re.findall(r"aafsOver\.(?!destroy)(\w+)", left)):
        assert re.search(rf"^    property (int|bool) {name}:", COLUMN, re.M), name
    assert COLUMN.count("{") == COLUMN.count("}") and "\r" not in COLUMN
    assert f"OVER={at.COLUMN} " in rf.read("/Data/mnt-wt/custom/start.d/64-aafs.sh").decode()


@needs_sh
@pytest.mark.parametrize("size, column, state", [
    ("1920,1440", "aatemp", "on: drawn by Android Auto full screen"), ("1920,1440", None, "off: this screen's side column"),
    ("800,960", None, "off: no "), ("", None, "off: no ")])
def test_wide_screens_leave_it_to_the_side_column(tmp_path, size, column, state):
    (tmp_path / "size").write_text(size + "\n", newline="\n")
    if column:
        (tmp_path / "column").write_text(column)
    (tmp_path / "conf").write_text("ENABLED=1\n", newline="\n")
    body = SCRIPT.replace("\ncase $1 in\n--feed)", "\nCONF=conf R=run NOW=now SCREEN=size COLUMN=column STATE=state PIDFILE=pid "
                          "QML=none PROC=.\n: > mounts\ncase $1 in\n--feed)")
    (tmp_path / "t.sh").write_text(body, encoding="utf-8", newline="\n")
    subprocess.run([SH, "t.sh"], cwd=tmp_path, capture_output=True, timeout=60)
    assert (tmp_path / "state").read_text().startswith(state)


@needs_sh
def test_box_goes_in_last_and_only_into_the_window_it_knows(tmp_path):
    (tmp_path / "w.qml").write_bytes(WINDOW.encode())
    out = run(tmp_path, "fits w.qml && add_box w.qml")
    want = WINDOW.splitlines()
    first = next(i for i, line in enumerate(out) if "nac-toolbox" in line)
    assert out[:first] == want[:-2] and out[-2:] == want[-2:]
    box = "\n".join(out[first:-2])
    assert box.count("{") == box.count("}") and box.count("(") == box.count(")") and "id: nacTemp\n" in box

    (tmp_path / "crlf.qml").write_bytes(WINDOW.replace("\n", "\r\n").encode() + b"\r\n")
    assert run(tmp_path, "fits crlf.qml && echo fits") == ["fits"]
    for n, other in enumerate((WINDOW + "Item {}\n", WINDOW.replace("id: globalcontainer", "id: other"), "")):
        (tmp_path / f"{n}.qml").write_bytes(other.encode())
        assert run(tmp_path, f"fits {n}.qml >/dev/null || echo refused") == ["refused"]


# --- the manager -----------------------------------------------------------------------

def test_commands_fit_the_uart_and_name_the_files():
    from nac_manager.shell.command_runner import CommandRunner
    from nac_manager.transports.serial_uart import MockTransport

    runner = CommandRunner(MockTransport())
    for cmd in (at.apply_command(), at.remove_command(True), at.remove_command(False), at.read_conf_command()):
        assert len(runner._frame(cmd, "0" * 16).encode()) <= 1000
    assert {f"{at.CUSTOM}/{f}" for f in uu.files_of("aatemp")} == {at.START, at.CONF, at.COLUMN, at.DESCRIPTION}
    assert at.parse_state("x\nAT_STATE=on\n") == "on" and at.parse_state("nothing\n") is None


@needs_sh
@pytest.mark.parametrize("keep", [True, False])
def test_remove_command(tmp_path, keep):
    root = tmp_path.as_posix()
    for path in (at.START, at.CONF, at.COLUMN, at.DESCRIPTION):
        (tmp_path / path[1:]).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path[1:]).write_text("ENABLED=1\n", newline="\n")
    (tmp_path / at.START[1:]).write_text(f"cat {root}{at.CONF} > {root}/seen\n", newline="\n")
    cmd = at.remove_command(keep).replace("/Data/", f"{root}/Data/").replace("/run/", f"{root}/run/").replace("/tmp/", f"{root}/")
    (tmp_path / "r.sh").write_text(cmd + "\n", newline="\n")
    r = subprocess.run([SH, "r.sh"], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert "AT_REMOVED" in r.stdout
    assert (tmp_path / "seen").read_text() == "ENABLED=0\n"  # switched off first
    left = [p.name for p in (tmp_path / "Data").rglob("*") if p.is_file()]
    assert left == (["aatemp.conf"] if keep else [])
    if keep:
        assert (tmp_path / at.CONF[1:]).read_text() == "ENABLED=1\n"


def test_tasks_are_wired():
    import nac_manager.app  # noqa: F401  registers the actions
    from nac_manager.tasks import coerce_values, get_task
    from nac_manager.tui.task_navigation import APP_GROUPS, TEXT

    assert APP_GROUPS["aatemp"] == ("aatemp_install", "aatemp_settings", "aatemp_remove")
    for task in APP_GROUPS["aatemp"]:
        assert task in TEXT and get_task(task).steps[0].action_id == task
    settings = get_task("aatemp_settings")
    values, errors = coerce_values(settings, {"enabled": True, "x": "1500"})
    assert errors == {}
    plan = settings.plans(values, None)[0][1]  # type: ignore[arg-type]
    for line in ("ENABLED=1", "X=1500", "Y=0"):
        assert any(line in c for c in plan.nac_commands)
