"""Android Auto full screen (nac/apps/aafs/src/, docs/research/AA_FULLSCREEN.md): the settings
file, the commands, start.d/64-aafs.sh (run for real in a local sh with fake
services), the library's patch words and the Tasks."""

from __future__ import annotations

import hashlib
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from nac_manager import aafs as af
from nac_manager import remote_files as rf
from nac_manager import usbupdate as uu

SH = shutil.which("sh")
needs_sh = pytest.mark.skipif(not SH or not shutil.which("sha256sum"), reason="no POSIX tools")
NAC_SRC = Path(__file__).resolve().parents[2] / "nac"


# --- the settings file -----------------------------------------------------------------

def test_repo_default_file_is_the_rendered_defaults():
    assert rf.read(af.CONF) == af.render_conf(af.AafsSettings())
    assert af.AafsSettings().FULLSCREEN == 0


def test_parse_conf_and_errors():
    assert af.parse_conf(af.render_conf(af.AafsSettings(FULLSCREEN=1)).decode()) == af.AafsSettings(FULLSCREEN=1)
    assert af.parse_conf("FULLSCREEN=1\nFULLSCREEN=0  # off\n").FULLSCREEN == 0
    assert af.parse_conf("FULLSCREEN=yes\n") == af.AafsSettings()
    assert af.AafsSettings(FULLSCREEN=2).errors() == {"FULLSCREEN": "0 or 1"}
    s = af.AafsSettings(TEMPERATURE=1, TEMP_X=1500, TEMP_Y=0)
    assert af.parse_conf(af.render_conf(s).decode()) == s and not s.errors()
    assert af.parse_conf("TEMP_X=left\nTEMP_Y=9999  # too low\n") == af.AafsSettings(TEMP_Y=668)  # as the QML
    assert af.AafsSettings(TEMP_X=1781, TEMP_Y=-1).errors() == {"TEMP_X": "0 to 1780", "TEMP_Y": "0 to 668"}
    assert af.parse_conf("FULLSCREEN=1\nHIDE_COLUMNS=0\n") == af.AafsSettings(FULLSCREEN=1)  # gone: ignored


# --- status and commands -------------------------------------------------------------------

def test_parse_status():
    st = af.parse_status("AF_INSTALLED\nAF_SCRIPT\nAF_DROPIN\nAF_MOUNTED\nAF_PATCHED=77\nAF_STATE=on: x\n")
    assert st.installed and st.script and st.dropin and st.mounted and st.patched_pid == "77"
    assert st.anything_on and st.state == "on: x"
    st = af.parse_status("AF_INSTALLED\nAF_SCRIPT\nAF_STATE=off: FULLSCREEN=0\n")
    assert not st.anything_on
    st = af.parse_status("AF_COLUMNS\n")
    assert st.columns and st.anything_on


def test_commands():
    from nac_manager.shell.command_runner import CommandRunner
    from nac_manager.transports.serial_uart import MockTransport

    apply = af.apply_command()
    runner = CommandRunner(MockTransport())
    for cmd in (apply, af.status_command()):
        assert len(runner._frame(cmd, "0" * 16).encode()) <= 1000
    assert f"rm -f {af.FAILED}" in apply and af.START in apply
    assert f"rm -f {af.FAILED}" not in af.apply_command(retry_failed=False)
    rm = af.remove_command(keep_settings=True)
    assert "FULLSCREEN=0" in rm and af.LIB in rm and af.DESCRIPTION in rm
    assert rm.index("sh " + af.START) < rm.index("rm -f " + af.LIB)  # switched off before deleting
    assert f"{af.CONF}.keep" in rm and af.CONF in af.remove_command(keep_settings=False).split("rm -f ", 2)[-1]


def test_files():
    assert rf.is_binary(af.LIB)
    data = rf.read(af.START)
    assert data.startswith(b"#!/bin/sh\n") and b"\r" not in data
    assert set(uu.files_of("aafs")) == {"bin/libnac-aafs.so", "start.d/64-aafs.sh", "etc/aafs.conf",
                                        "share/aafs/settings", "share/aafs/clash", "share/aafs/nac-aafs.service",
                                        "share/aafs/nac-aafs-columns.service", "share/aafs/columns-early.sh"}


def test_settings_description():
    text = rf.read(af.DESCRIPTION).decode("ascii")
    assert "\r" not in text
    lines = [line for line in text.splitlines() if line and not line.startswith("#")]
    head = dict(line.split("=", 1) for line in lines if "=" in line)
    assert head == {"title": "Android Auto full screen", "file": "etc/aafs.conf",
                    "apply": "restart start.d/64-aafs.sh"}
    assert af.CONF.endswith("/" + head["file"]) and af.START.endswith(head["apply"].split()[1])
    rows = [line.split(None, 4) for line in lines if "=" not in line]
    defaults = af.AafsSettings()
    assert [r[:4] for r in rows] == [
        [key, "bool", "-", str(getattr(defaults, key))] if key in af.SWITCHES else
        [key, "int", "{}..{}".format(*af.RANGES[key]), str(getattr(defaults, key))] for key in af.KEYS]


def test_qml_reads_the_settings_as_the_manager_writes_them():
    """The left column's QML has the defaults and limits itself, and the box stays on the screen."""
    script = rf.read(af.START).decode()
    left = re.search(r"(?s)^COL_LEFT='(.*?)'$", script, re.M)[1]
    d = af.AafsSettings()
    assert f"{{ TEMPERATURE: {d.TEMPERATURE}, TEMP_X: {d.TEMP_X}, TEMP_Y: {d.TEMP_Y} }}" in left
    assert f"property int aafsX: {d.TEMP_X}\n" in left and f"property int aafsY: {d.TEMP_Y}\n" in left
    width, height = map(int, re.search(r"width: (\d+); height: (\d+)", left).groups())
    assert af.RANGES["TEMP_X"][1] == 1920 - width and af.RANGES["TEMP_Y"][1] == 720 - height
    assert f"Math.min(v.TEMP_X, {1920 - width})" in left and f"Math.min(v.TEMP_Y, {720 - height})" in left
    assert f'"file://{af.CONF}"' in left
    for name in ("COL_INSERT", "COL_LEFT", "COL_RIGHT"):  # echoed by the shell
        assert "\\" not in re.search(rf"(?s)^{name}='(.*?)'$", script, re.M)[1]


def test_patch_words_agree():
    """The library patches the words AA_FULLSCREEN.md describes, and 64-aafs.sh checks
    for the firmware they were read from."""
    tables = _patch_tables()
    area = tables["visible_area"]
    assert [w[1] for w in area if w[0] >= 0xa0] == [0x9a000005, 0xe2437e4b, 0xe3a0ce4b, 0xe1a0300c,
                                                     0xe584c02c, 0xe08220a7, 0xe5842024]
    assert [w[2] for w in area if w[0] >= 0xa0] == [0xe3a03d1e, 0xe3a02000, 0xe584302c, 0xe5842024,
                                                     NOP, NOP, NOP]
    assert (0x84, 0xe3530e4b, 0xe3530e4b) in area  # the 1200 cap, only checked
    # the fallbacks: 720p gets height margin 240 (r3), 480p 160 (r2), at [sp, #0xc]
    fb = {w[0]: w for w in tables["fallbacks"]}
    assert fb[0xec][2] == 0xe58d300c and fb[0x118][2] == 0xe58d200c and fb[0xfc][2] == NOP
    assert fb[0xe8][1:] == (0xe3a030f0, 0xe3a030f0) and fb[0x10c][1:] == (0xe3a020a0, 0xe3a020a0)
    # the 720p crop: source right/bottom 1280/600, target 0,180,1920,900, stored with one stm
    crop = [w[2] for w in tables["crop720"] if w[1] != w[2]]
    assert crop == [0xe3a01c05, 0xe3a02f96, 0xe3a03000, 0xe3a050b4, 0xe3a0bd1e, 0xe3a0cfe1,
                    0xe28defe5, 0xe88e182e]
    # touches: x * k, (y - 180) * k, k = 0xaaab/65536 for a 1280 wide frame, else 0x10000/65536
    touch = [w[2] for w in tables["touch_y"] if w[1] != w[2]]
    assert touch == [0xe5980000, 0xe5981004, 0xe35e0c05, 0x030acaab, 0x13a0c801, 0xe24110b4,
                     0xe0000c90, 0xe0010c91, 0xe1a00840, 0xe1a01841, 0xe589003c, 0xe5891040, NOP]
    assert (1919 * 0xaaab) >> 16 == 1279 and ((899 - 180) * 0xaaab) >> 16 == 479
    c = (NAC_SRC / "apps" / "aafs" / "src" / "aafs.c").read_text(encoding="utf-8")
    assert "_ZN20AAutoHMIUIFwkAdaptor14getVisibleAreaEv" in c
    assert "CAAPVideoScreenSize39getListOfAllPossibleVideoConfigurationsEv" in c
    assert re.findall(r"(?m)^(?:HMI_SHAS=\")?([0-9a-f]{64}):([\d.]+)\"?$", rf.read(af.START).decode()) == list(HMI_SHAS.items())
    assert re.findall(r'\{"([\d./]+)", SITE\(', c) == ["42.01.72.32", "42.03.31.32/42.03.33.42"]


def test_patch_words_agree_4203():
    """42.03.31.32's patches do what 42.01.72.32's do, in that firmware's code."""
    tables = _patch_tables()
    area = [w[2] for w in tables["visible_area_4203"] if w[1] != w[2]]
    assert area == [0xe3a04d1e, 0xe3a08000, 0xe589402c, 0xe5898024, NOP, NOP, NOP]  # x 0, width 1920
    assert (0x6e8, 0xe3540c05, 0xe3540c05) in tables["visible_area_4203"]  # the 1280 cap, only checked
    fb = {w[0]: w[2] for w in tables["fallbacks_4203"]}
    assert fb[0xdc] == 0xe3a030f0 and fb[0xf4] == 0xe58d3014 and fb[0x100] == 0xe3a020f0  # 720p: 240
    assert fb[0x128] == 0xe3a020a0 and fb[0x13c] == 0xe58d2014 and fb[0x14c] == 0xe3a020a0  # 480p: 160
    # the crop's three copies all become the same 8 words
    crop = [w[2] for w in tables["crop720_4203"] if w[1] != w[2]]
    one = [0xe3a00c05, 0xe3a01f96, 0xe3a02000, 0xe3a030b4, 0xe3a0cd1e, 0xe3a0efe1, 0xe28dafe9, 0xe88a500f]
    assert crop == one * 3
    # x and y helpers: k as in 42.01.72.32, y less 180
    touch = [w[2] for w in tables["touch_4203"] if w[1] != w[2]]
    head = [0xe5902084, 0xe3520c05, 0x030a3aab, 0x13a03801]
    assert touch == head + [0xe0000391, 0xe1a00840, 0xe12fff1e] + head + [0xe24110b4, 0xe0000391, 0xe1a00840,
                                                                         0xe12fff1e]


HMI_SHAS = {"b7d3a29c64d4fb2ab88f6a12c273b569d6dbbd72233124801c684c9622a8a270": "42.01.72.32",
            "ab2ac924ea397347cc2a9bb00defe68a547d1afc12470385301bdd5c6fd3a3cc": "42.03.31.32",
            "3dee14d35b2acc8d4070639931c0a2b32dc18e9561a17ffb1e51a00cdb87d538": "42.03.33.42"}


NOP = 0xe1a00000
FIRMWARE = NAC_SRC.parent / "42.01.72.32_NAC-r0_extracted"


def _patch_tables() -> dict[str, list[tuple[int, int, int]]]:
    """aafs.c's tables of {offset, stock word, patched word}, by name."""
    c = (NAC_SRC / "apps" / "aafs" / "src" / "aafs.c").read_text(encoding="utf-8")
    out = {}
    for name, body in re.findall(r"static const struct word (\w+)\[\] = \{(.*?)\n\};", c, re.S):
        out[name] = [(int(a, 16), int(b, 16), NOP if d == "NOP" else int(d, 16))
                     for a, b, d in re.findall(r"\{(0x[0-9a-f]+), (0x[0-9a-f]+), (0x[0-9a-f]+|NOP)\}", body)]
    assert set(out) == {"visible_area", "fallbacks", "crop720", "touch_y",
                        "visible_area_4203", "fallbacks_4203", "crop720_4203", "touch_4203"}
    return out


def _words_at(lib, vaddr: int, offsets) -> list[int]:
    """Words of a prelinked ARM ELF at vaddr + each offset, through its section headers."""
    d = lib.read_bytes()
    shoff, = struct.unpack_from("<I", d, 0x20)
    shentsize, shnum = struct.unpack_from("<HH", d, 0x2e)
    secs = [struct.unpack_from("<IIIIIIIIII", d, shoff + i * shentsize) for i in range(shnum)]

    def offset(v):
        return next(v - s[3] + s[4] for s in secs if s[3] and s[1] != 8 and s[3] <= v < s[3] + s[5])
    return [struct.unpack_from("<I", d, offset(vaddr + o))[0] for o in offsets]


@pytest.mark.skipif(not FIRMWARE.is_dir(), reason="the extracted 42.01.72.32 firmware isn't here")
def test_stock_words_are_the_firmwares():
    tables = _patch_tables()
    for name, lib, fn in (("visible_area", "usr/lib/ovip/AAuto/libAAutoHMILib.so.1.0.0", 0x2ef49a14),
                          ("fallbacks", "usr/lib/ovip/Android/libAndroidAutoAppLogic.so", 0x2ee57d80),
                          ("crop720", "usr/bin/conn_AndroidAutoProjection.out", 0x762c4),
                          ("touch_y", "usr/bin/conn_AndroidAutoProjection.out", 0x78638)):
        words = tables[name]
        assert _words_at(FIRMWARE / lib, fn,[w[0] for w in words]) == [w[1] for w in words], name


FIRMWARES = NAC_SRC.parent.parents[2] / "NAC_experiment" / "NAC_firmware"  # only on the owner's PC
HMI = "usr/lib/ovip/AAuto/libAAutoHMILib.so.1.0.0"
LOGIC = "usr/lib/ovip/Android/libAndroidAutoAppLogic.so"
SERVICE = "usr/bin/conn_AndroidAutoProjection.out"
AREA = "_ZN20AAutoHMIUIFwkAdaptor14getVisibleAreaEv"
LIST = "_ZN7connsvc11androidauto2al19CAAPVideoScreenSize39getListOfAllPossibleVideoConfigurationsEv"
SITES = {"42.01.72.32": (("visible_area", HMI, AREA), ("fallbacks", LOGIC, LIST),
                         ("crop720", SERVICE, 0x762c4), ("touch_y", SERVICE, 0x78638)),
         "42.03.31.32": (("visible_area_4203", HMI, AREA), ("fallbacks_4203", LOGIC, LIST),
                         ("crop720_4203", SERVICE, 0x76f98), ("touch_4203", SERVICE, 0x78f9c))}


@pytest.mark.skipif(not FIRMWARES.is_dir(), reason="the unpacked firmwares aren't here")
@pytest.mark.parametrize("version, tables", [("42.01.72.32", "42.01.72.32"), ("42.03.31.32", "42.03.31.32"),
                                             ("42.03.33.42", "42.03.31.32")])
def test_each_firmware_fits_its_tables_only(version, tables):
    """The stock words are each firmware's own, and the other firmware's don't fit, so the
    library picks the right one; HMI_SHAS has the firmware's libAAutoHMILib."""
    sys.path.insert(0, str(NAC_SRC.parent / "tools"))
    from firmware_tables import Library
    root = FIRMWARES / f"{version.replace('.', '-')}_NAC-r0"
    words = _patch_tables()
    assert HMI_SHAS[hashlib.sha256((root / HMI).read_bytes()).hexdigest()] == version
    for fw, sites in SITES.items():
        for name, path, where in sites:
            lib = Library((root / path).read_bytes())
            fn = lib.symbols()[where] if isinstance(where, str) else where
            fits = all(lib.word(fn + off) == stock for off, stock, _ in words[name])
            assert fits == (fw == tables), (version, name)


@needs_sh
def test_script_parses(tmp_path):
    f = tmp_path / "s.sh"
    f.write_bytes(rf.read(af.START))
    assert subprocess.run([SH, "-n", f.as_posix()], capture_output=True).returncode == 0


# --- 64-aafs.sh with fake services -------------------------------------------------------

# Restarting AndroidAutoApp gives a new pid; with the drop-in it maps the library and
# reports "patched" (or "mismatch" when $T/broken exists, like a firmware it doesn't fit)
FAKE_SYSTEMCTL = r"""#!/bin/sh
echo "systemctl $*" >> "$T/calls"
case "$1 $2" in
  "restart ovip-sys-connsrv-androidauto.service")
    p=$(( $(cat "$T/pid") + 1 )); echo $p > "$T/pid"; mkdir -p "$T/proc/$p"; : > "$T/proc/$p/maps"
    if [ -f "$T/dropin/50-aafs.conf" ]; then
      echo "2ef00000 r-xp /x/libnac-aafs.so" > "$T/proc/$p/maps"
      if [ -f "$T/broken" ]; then echo "pid=$p mismatch 0x2ef49ab4" >> "$T/log"
      elif [ -f "$T/partial" ]; then echo "pid=$p patched 0x2ef49ab4 fallbacks=mismatch" >> "$T/log"
      else echo "pid=$p patched 0x2ef49ab4 fallbacks=already firmware=42.01.72.32" >> "$T/log"; fi
    fi ;;
esac
case "$1" in is-active) exit 0 ;; esac
exit 0
"""
# only the early step's own time limit is really waited for
FAKE_SLEEP = """#!/bin/sh
[ "$1" = 12 ] && exec /usr/bin/sleep "${EARLY_LIMIT:-12}"
exit 0
"""
FAKE_MOUNT = r"""#!/bin/sh
echo "mount $*" >> "$T/calls"
echo "tmpfs $3 tmpfs rw 0 0" >> "$T/proc/mounts"
"""
FAKE_UMOUNT = r"""#!/bin/sh
echo "umount $*" >> "$T/calls"
grep -v " $2 " "$T/proc/mounts" > "$T/m.new"; mv "$T/m.new" "$T/proc/mounts"
"""


class Nac:
    def __init__(self, tmp: Path, firmware: str = "42.01.72.32"):
        self.t = tmp
        b = tmp / "bin"
        b.mkdir()
        for name, body in (("systemctl", FAKE_SYSTEMCTL), ("mount", FAKE_MOUNT), ("umount", FAKE_UMOUNT),
                           ("pidof", '#!/bin/sh\ncat "$T/pid"\n'), ("sleep", FAKE_SLEEP),
                           ("flock", "#!/bin/sh\nexit 0\n")):
            (b / name).write_text(body, newline="\n")
            (b / name).chmod(0o755)
        (tmp / "pid").write_text("100\n")
        (tmp / "systemd").mkdir()
        (tmp / "proc" / "100").mkdir(parents=True)
        (tmp / "proc" / "100" / "maps").write_text("")
        (tmp / "proc" / "mounts").write_text("ubi0_51 / ubifs ro 0 0\n")
        self.home = tmp / "home"
        self.home.mkdir()
        (self.home / ".asoundrc").write_text("pcm\n")
        self.lib = tmp / "libnac-aafs.so"
        self.lib.write_bytes(b"\x7fELF aafs")
        self.hmi = tmp / "libAAutoHMILib.so"
        self.hmi.write_bytes(b"\x7fELF hmi 42.01")
        self.conf = tmp / "aafs.conf"
        self.qml = tmp / "qml"
        self.qml.mkdir()
        for name, body in (("LWHDScreenUILogicZ5.qml", "Item {\n    height: 720\n    width: 320\n}\n"),
                           ("RWHDScreenUILogicZ5.qml", "Item {\n    width: 320\n    x: 1600\n}\n")):
            (self.qml / name).write_text(body, newline="\n")
        self.state = tmp / "state"
        self.failed = tmp / "failed"
        self.dropin = tmp / "dropin" / "50-aafs.conf"
        p = lambda x: x.as_posix()  # noqa: E731
        sha = hashlib.sha256(self.hmi.read_bytes()).hexdigest()
        script = rf.read(af.START).decode()
        # the fake library passes as the firmware asked for
        script, n = re.subn(rf'(?m)^(HMI_SHAS=")?[0-9a-f]{{64}}:{re.escape(firmware)}(?="?$)',
                            lambda m: f"{m.group(1) or ''}{sha}:{firmware}", script)
        assert n == 1, f"no HMI_SHAS line for {firmware}: update the test"
        for side in ("L", "R"):
            qsha = hashlib.sha256((self.qml / f"{side}WHDScreenUILogicZ5.qml").read_bytes()).hexdigest()
            script = re.sub(rf"(?m)^Q{side}_SHA=[0-9a-f]{{64}}", f"Q{side}_SHA={qsha}", script)
        for old, new in (("C=/Data/mnt-wt/custom/etc/aafs.conf", f"C={p(self.conf)}"),
                         ("L=/Data/mnt-wt/custom/bin/libnac-aafs.so", f"L={p(self.lib)}"),
                         ("FAILED=/Data/mnt-wt/custom/etc/aafs.failed", f"FAILED={p(self.failed)}"),
                         ("HMILIB=/usr/lib/ovip/AAuto/libAAutoHMILib.so.1.0.0", f"HMILIB={p(self.hmi)}"),
                         ("D=/run/systemd/system/ovip-sys-connsrv-androidauto.service.d", f"D={p(tmp / 'dropin')}"),
                         ("R=/run/nac-aafs", f"R={p(tmp / 'run')}"),
                         ("H=/home/root", f"H={p(self.home)}"),
                         ("STATE=/tmp/nac-aafs.state", f"STATE={p(self.state)}"),
                         ("LOG=/tmp/nac-aafs.log", f"LOG={p(tmp / 'log')}"),
                         ("LOCK=/run/nac-aa.lock", f"LOCK={p(tmp / 'lock')}"),
                         ("/Data/mnt-wt/custom/var/aafs.armed", p(tmp / "var" / "armed")),
                         ("/Data/mnt-wt/custom/var/aafs.tries", p(tmp / "var" / "tries")),
                         ("ENVF=/run/nac-aafs.env", f"ENVF={p(tmp / 'env')}"),
                         ("EARLY_LOG=/run/nac-aafs.early.log", f"EARLY_LOG={p(tmp / 'early.log')}"),
                         ("EARLY_UNIT=/Data/mnt-wt/custom/share/aafs/", f"EARLY_UNIT={p(NAC_SRC / 'apps/aafs/share/aafs')}/"),
                         ("COL_UNIT=/Data/mnt-wt/custom/share/aafs/", f"COL_UNIT={p(NAC_SRC / 'apps/aafs/share/aafs')}/"),
                         ("COL_STORE=/Data/mnt-wt/custom/var/aafs-columns", f"COL_STORE={p(tmp / 'store')}"),
                         ("SYSTEMD=/etc/systemd/system", f"SYSTEMD={p(tmp / 'systemd')}"),
                         ("OSRELEASE=/etc/os-release", f"OSRELEASE={p(tmp / 'os-release')}"),
                         ("TURN=/run/nac-aafs.turn", f"TURN={p(tmp / 'turn')}"),
                         ("PROC=/proc", f"PROC={p(tmp / 'proc')}"),
                         ("QD=/media/datastore/ui/HMIApplications/UIFramework/UIFwkApplications/"
                          "HMIInternalApplication/qml/StatusBar", f"QD={p(self.qml)}")):
            assert script.count(old) == 1, f"the script's paths changed: update the test ({old})"
            script = script.replace(old, new)
        self.script = script
        early = rf.read(af.COLUMNS_EARLY).decode()
        for old, new in (("S=/Data/mnt-wt/custom/var/aafs-columns", f"S={p(tmp / 'store')}"),
                         ("R=/run/nac-aafs", f"R={p(tmp / 'run')}"),
                         ("QM=/mnt/mmc_ovip/media/datastore/ui/HMIApplications/UIFramework/UIFwkApplications/"
                          "HMIInternalApplication/qml/StatusBar", f"QM={p(self.qml)}"),
                         ("READY=/run/emmc_mounted_ro", f"READY={p(tmp / 'pid')}"),
                         ("OSRELEASE=/etc/os-release", f"OSRELEASE={p(tmp / 'os-release')}"),
                         ("PROC=/proc", f"PROC={p(tmp / 'proc')}"),
                         ("exec > /run/nac-aafs-columns.log", f"exec > {p(tmp / 'columns.log')}")):
            assert len(re.findall("(?m)^" + re.escape(old), early)) == 1, f"columns-early.sh changed: update the test ({old})"
            early = re.sub("(?m)^" + re.escape(old), lambda m: new, early)
        self.columns_script = early
        self.env = {"PATH": f"{p(b)}:/usr/bin:/bin", "T": p(tmp)}

    def on_without_columns(self) -> None:
        """Full screen on, with side columns the script doesn't know: it leaves those alone."""
        (self.qml / "RWHDScreenUILogicZ5.qml").write_text("Item {\n    width: 321\n}\n", newline="\n")
        self.conf.write_text("FULLSCREEN=1\n")

    def run(self, *args: str) -> subprocess.CompletedProcess:
        (self.t / "calls").write_text("")
        # from a file: Windows mangles quotes in a long "sh -c" argument
        f = self.t / "64-aafs.sh"
        f.write_text(self.script, newline="\n")
        return subprocess.run([SH, f.as_posix(), *args], capture_output=True, text=True, env=self.env)

    def columns_early(self, uptime: str = "4.75") -> str:
        """nac-aafs-columns.service, done at *uptime*; returns what it logged."""
        (self.t / "calls").write_text("")
        (self.t / "proc" / "uptime").write_text(f"{uptime} 3.00\n")
        f = self.t / "columns-early.sh"
        f.write_text(self.columns_script, newline="\n")
        r = subprocess.run([SH, f.as_posix()], capture_output=True, text=True, env=self.env)
        assert r.returncode == 0
        return (self.t / "columns.log").read_text()

    def columns_start(self, ticks: int) -> None:
        """Their process started *ticks* 1/100 s after power-on."""
        stat = f"500 (HMIInternal App) S {' '.join(['0'] * 18)} {ticks} 0 0\n"
        (self.t / "proc" / "500" / "stat").write_text(stat)

    def reboot(self) -> None:
        """Power off and on: /run, /tmp and the mounts are gone, and nothing has started yet."""
        for name in ("run", "dropin"):
            shutil.rmtree(self.t / name, ignore_errors=True)
        for name in ("turn", "env", "state", "log", "early.log"):
            (self.t / name).unlink(missing_ok=True)
        (self.t / "proc" / "mounts").write_text("ubi0_51 / ubifs ro 0 0\n")
        (self.t / "pid").write_text("\n")

    def first_start(self) -> None:
        """The app starts, with what systemd reads from the early step's file."""
        (self.t / "pid").write_text("500\n")
        d = self.t / "proc" / "500"
        d.mkdir(exist_ok=True)
        early = (self.t / "env").exists()
        (d / "maps").write_text("2ef00000 r-xp /x/libnac-aafs.so\n" if early else "")
        (self.t / "log").write_text("pid=500 patched 0x2ef49ab4 fallbacks=patched\n" if early else "")

    def calls(self) -> list[str]:
        return (self.t / "calls").read_text().splitlines()

    def restarts(self) -> list[str]:
        return [c.split()[2] for c in self.calls() if c.startswith("systemctl restart")]

    def mounted(self) -> bool:
        return f" {self.home.as_posix()} " in (self.t / "proc" / "mounts").read_text()

    def columns(self) -> int:
        text = (self.t / "proc" / "mounts").read_text()
        return sum(f" {(self.qml / n).as_posix()} " in text
                   for n in ("LWHDScreenUILogicZ5.qml", "RWHDScreenUILogicZ5.qml"))


ALL_THREE = ["ovip-sys-connsrv-androidauto.service", "bluetooth.service", "oip-pi-androidauto.service"]
COLUMNS = "ovip-sys-hmi-uifwkappprocess.service"


@needs_sh
def test_64_off_by_default_touches_nothing(tmp_path):
    nac = Nac(tmp_path)
    r = nac.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert nac.restarts() == [] and not nac.mounted() and not nac.dropin.exists()
    assert nac.state.read_text().startswith("off: FULLSCREEN=0")


@needs_sh
def test_64_stays_off_next_to_a_clash(tmp_path):
    nac = Nac(tmp_path)
    clash = tmp_path / "clash"
    nac.script = nac.script.replace(f"CLASH={af.CLASH}", f"CLASH={clash.as_posix()}")
    nac.conf.write_text("FULLSCREEN=1\n")
    assert nac.run().returncode == 0 and nac.mounted()
    clash.write_text("echo clashes with 03-x\n", newline="\n")
    r = nac.run()  # installed while ours was on: taken out
    assert r.returncode == 0, r.stdout + r.stderr
    assert not nac.mounted() and not nac.dropin.exists()
    assert nac.state.read_text().startswith("off: clashes with 03-x")
    nac.run()
    assert nac.restarts() == []
    clash.write_text("")  # removed: back by itself
    nac.run()
    assert nac.mounted() and nac.state.read_text().startswith("on:")


@needs_sh
@pytest.mark.parametrize("firmware", ["42.01.72.32", "42.03.31.32", "42.03.33.42"])
def test_64_on_then_off(tmp_path, firmware):
    nac = Nac(tmp_path, firmware)
    nac.conf.write_text("FULLSCREEN=1  # on\n")
    r = nac.run()
    assert r.returncode == 0, r.stdout + r.stderr
    # the app first, then Bluetooth (stuck otherwise), then the projection service, then the columns
    assert nac.restarts() == ALL_THREE + [COLUMNS]
    assert nac.columns() == 2
    copy = (tmp_path / "run" / "qml" / "RWHDScreenUILogicZ5.qml").read_text()
    assert copy.index("    width: 320\n") < copy.index('statusBarState === "SMALL"') < copy.index("    x: 1600")
    assert copy.count("aafsHide") == 3
    assert nac.mounted() and nac.dropin.read_text() == f"[Service]\nEnvironment=LD_PRELOAD={nac.lib.as_posix()}\n"
    cfg = (tmp_path / "run" / "home" / "cfg").read_text()
    assert "videoResolution=1080p" in cfg and "screenHeight=1080" in cfg and "heigthMargin=360" in cfg
    assert (tmp_path / "run" / "home" / ".asoundrc").read_text() == "pcm\n"  # the rest of /home/root kept
    assert nac.state.read_text().startswith(f"on: AndroidAutoApp pid 101 patched (firmware {firmware})")

    nac.run()  # nothing changed: nothing restarted
    assert nac.restarts() == [] and nac.state.read_text().startswith("on:")

    nac.conf.write_text("FULLSCREEN=0\n")
    r = nac.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert nac.restarts() == ALL_THREE + [COLUMNS] and not nac.mounted() and not nac.dropin.exists()
    assert nac.columns() == 0 and not (tmp_path / "run" / "qml").exists()
    assert not (tmp_path / "run" / "home").exists() and nac.state.read_text().startswith("off:")
    nac.run()
    assert nac.restarts() == []


@needs_sh
def test_64_restarts_cannot_leave_the_app_connecting(tmp_path):
    """The app is stopped before the service, and the service stays down until the new app and
    Bluetooth are up (2026-12-25: a restart while connecting left the app stuck)."""
    nac = Nac(tmp_path)
    nac.on_without_columns()
    nac.run()
    app, bt, service = ALL_THREE
    calls = [c for c in nac.calls() if c.split()[1] in ("stop", "restart")]
    assert calls == [f"systemctl stop {app}", f"systemctl stop {service}", f"systemctl restart {app}",
                     f"systemctl restart {bt}", f"systemctl restart {service}"]
    assert (tmp_path / "turn").exists()  # 65 and 66 may take the lock now


@needs_sh
def test_64_early_needs_no_restart(tmp_path):
    nac = Nac(tmp_path)
    nac.conf.write_text("FULLSCREEN=1\n")
    armed, tries = tmp_path / "var" / "armed", tmp_path / "var" / "tries"

    nac.reboot()
    nac.run("--early")  # nothing was seen working yet
    assert nac.calls() == [] and not nac.mounted() and not nac.dropin.exists() and not (tmp_path / "env").exists()

    nac.first_start()
    nac.run()  # the normal run switches it on, sees it work, and installs the step
    assert nac.restarts() == ALL_THREE + [COLUMNS] and armed.exists()
    unit = tmp_path / "systemd" / "nac-aafs.service"
    assert unit.read_bytes() == rf.read("/Data/mnt-wt/custom/share/aafs/nac-aafs.service")
    conf = tmp_path / "systemd" / f"{ALL_THREE[0]}.d" / "50-nac-aafs.service.conf"
    assert conf.read_text() == f"[Service]\nEnvironmentFile=-{(tmp_path / 'env').as_posix()}\n"

    nac.reboot()
    nac.run("--early")
    assert not [c for c in nac.calls() if c.startswith("systemctl")]  # nothing (re)started, no reload
    assert nac.mounted() and nac.columns() == 0 and nac.dropin.exists() and tries.read_text() == "1\n"
    assert (tmp_path / "env").read_text() == f"LD_PRELOAD={nac.lib.as_posix()}\n"

    nac.first_start()
    nac.run()
    assert nac.restarts() == [COLUMNS]  # Android Auto and Bluetooth are left alone
    assert nac.state.read_text().startswith("on:") and "columns away" in nac.state.read_text()
    assert not tries.exists() and armed.exists()

    # the app is restarted later by something else: --early is run again then, and does nothing
    nac.run("--early")
    assert nac.calls() == [] and "too late" in (tmp_path / "early.log").read_text()

    # switched off while running: undone with restarts, and not early at the next start
    nac.conf.write_text("FULLSCREEN=0\n")
    nac.run()
    assert nac.restarts() == ALL_THREE + [COLUMNS] and not (tmp_path / "env").exists() and not armed.exists()

    r = nac.run("--unhook")
    assert r.returncode == 0 and not unit.exists() and not conf.exists()


@needs_sh
@pytest.mark.parametrize("change", ["library", "firmware"])
def test_64_early_only_with_what_was_seen_working(tmp_path, change):
    nac = Nac(tmp_path)
    nac.on_without_columns()
    (tmp_path / "os-release").write_text('BUILD_ID="42.01"\n')
    nac.run()
    nac.reboot()
    if change == "library":
        nac.lib.write_bytes(b"\x7fELF another build")
    else:
        (tmp_path / "os-release").write_text('BUILD_ID="42.03"\n')
    nac.run("--early")
    assert not nac.mounted() and not (tmp_path / "env").exists()


@needs_sh
def test_64_early_gives_up_after_three_starts_that_went_wrong(tmp_path):
    """The NAC restarted before the normal run saw it work, three times in a row."""
    nac = Nac(tmp_path)
    nac.on_without_columns()
    nac.run()
    for early in (True, True, True, False, False):
        nac.reboot()
        nac.run("--early")
        assert nac.mounted() == early and (tmp_path / "env").exists() == early
    nac.first_start()
    nac.run()  # with restarts, as before; then early again
    assert nac.restarts() == ALL_THREE and (tmp_path / "var" / "armed").exists()


@needs_sh
def test_64_early_stops_itself(tmp_path):
    """Left to systemd's time limit, Android Auto would wait 30 s more (its crash dump)."""
    nac = Nac(tmp_path)
    nac.on_without_columns()
    nac.run()
    nac.reboot()
    good = nac.script
    nac.script = good.replace("prepare || {", "while :; do :; done; prepare || {")
    assert nac.script != good
    nac.env["EARLY_LIMIT"] = "4"
    assert nac.run("--early").returncode == 0
    assert "stopped after" in (tmp_path / "early.log").read_text() and not (tmp_path / "env").exists()
    nac.script = good
    nac.first_start()
    nac.run()  # the normal run puts it right
    assert nac.restarts() == ALL_THREE and nac.state.read_text().startswith("on:")


def armed_columns(tmp_path) -> Nac:
    """A NAC whose normal run saw the changed side columns work, just powered on."""
    nac = Nac(tmp_path)
    nac.conf.write_text("FULLSCREEN=1\n")
    (tmp_path / "os-release").write_text('NAME="x"\nBUILD_ID="NAC_42.01#1-2"\n', newline="\n")
    assert "another firmware" in nac.columns_early() and nac.columns() == 0  # nothing seen working yet
    nac.run()
    assert (tmp_path / "store" / "armed").read_text() == "NAC_42.01#1-2\n"
    nac.reboot()
    return nac


@needs_sh
def test_64_columns_in_time_need_no_restart(tmp_path):
    nac = armed_columns(tmp_path)
    unit = tmp_path / "systemd" / "nac-aafs-columns.service"
    assert unit.read_bytes() == rf.read(af.COLUMNS_UNIT)
    nac.run("--early")
    assert "in place at 4.75 s" in nac.columns_early() and nac.columns() == 2
    assert not [c for c in nac.calls() if c.startswith("systemctl")]
    assert (tmp_path / "store" / "tries").read_text() == "1\n"
    nac.first_start()
    nac.columns_start(476)
    nac.run()
    assert nac.restarts() == [] and nac.columns() == 2 and "columns away" in nac.state.read_text()
    assert not (tmp_path / "store" / "tries").exists()

    nac.conf.write_text("FULLSCREEN=0\n")  # off: undone, and not early again
    nac.run()
    assert nac.restarts() == ALL_THREE + [COLUMNS] and nac.columns() == 0
    nac.reboot()
    nac.columns_early()
    assert nac.columns() == 0
    assert nac.run("--unhook").returncode == 0 and not unit.exists() and not (tmp_path / "store").exists()


@needs_sh
def test_64_columns_too_late_restart_their_process_once(tmp_path):
    nac = armed_columns(tmp_path)
    nac.run("--early")
    nac.columns_early("5.30")
    nac.first_start()
    nac.columns_start(490)
    nac.run()
    assert nac.restarts() == [COLUMNS] and nac.columns() == 2 and "columns away" in nac.state.read_text()
    nac.run()
    assert nac.restarts() == []
    nac.reboot()  # the next start tries again
    assert "in place" in nac.columns_early()


@needs_sh
@pytest.mark.parametrize("change", ["update", "damage"])
def test_64_columns_of_an_older_version_are_made_again(tmp_path, change):
    nac = armed_columns(tmp_path)
    if change == "update":
        old = nac.script
        nac.script = old.replace("opacity: aafsHide ? 0 : 1", "opacity: aafsHide ? 0 : 0.9")
        assert nac.script != old
    else:
        with open(tmp_path / "store" / "RWHDScreenUILogicZ5.qml", "a", newline="\n") as f:
            f.write("damaged\n")
    nac.run("--early")
    nac.columns_early()
    nac.first_start()
    nac.columns_start(476)
    nac.run()
    assert set(nac.restarts()) == {COLUMNS} and nac.columns() == 2
    kept = (tmp_path / "store" / "RWHDScreenUILogicZ5.qml").read_text()
    assert ("0.9" in kept) == (change == "update") and "damaged" not in kept
    assert (tmp_path / "store" / "armed").exists()


@needs_sh
def test_64_columns_early_gives_up_after_three_starts_or_on_another_firmware(tmp_path):
    nac = armed_columns(tmp_path)
    for early in (True, True, True, False):
        nac.reboot()
        nac.columns_early()
        assert (nac.columns() == 2) == early
    nac.first_start()
    nac.run()  # the old way, and early again after it
    assert COLUMNS in nac.restarts() and nac.columns() == 2 and not (tmp_path / "store" / "tries").exists()
    nac.reboot()
    (tmp_path / "os-release").write_text('BUILD_ID="NAC_42.03"\n', newline="\n")
    assert "another firmware" in nac.columns_early() and nac.columns() == 0


def test_columns_unit_never_holds_the_interface_up():
    lines = rf.read(af.COLUMNS_UNIT).decode().splitlines()
    assert not [x for x in lines if x.startswith(("Before=", "RequiredBy=", "WantedBy="))]
    for path in (af.COLUMNS_UNIT, af.COLUMNS_EARLY):
        assert b"\r" not in rf.read(path)
        assert path in af.remove_command()


@needs_sh
def test_64_early_app_that_does_not_come_up_is_put_right(tmp_path):
    nac = Nac(tmp_path)
    nac.on_without_columns()
    nac.run()
    nac.reboot()
    nac.run("--early")
    nac.run()  # no app running
    assert nac.restarts() == ALL_THREE and nac.state.read_text().startswith("on:")


def test_early_units_never_hold_the_nac_up():
    for app, script in (("aafs", "64-aafs.sh"), ("aanav", "65-aanav.sh")):
        unit = rf.read(f"/Data/mnt-wt/custom/share/{app}/nac-{app}.service").decode()
        assert "\r" not in unit and "TimeoutStartSec=30\n" in unit and "OnFailure" not in unit
        before = next(line for line in unit.splitlines() if line.startswith("Before="))
        assert "androidauto" in before and "hmi" not in before  # the interface never waits for it
        assert "ConditionPathExists=!/Data/mnt-wt/custom/disabled\n" in unit
        assert f"ExecStart=/bin/sh /Data/mnt-wt/custom/start.d/{script} --early\n" in unit


@needs_sh
def test_64_side_columns_follow_the_full_screen(tmp_path):
    nac = Nac(tmp_path)
    nac.conf.write_text("FULLSCREEN=1\nHIDE_COLUMNS=0\n")  # a setting of older versions: ignored
    assert nac.run().returncode == 0
    assert nac.restarts() == ALL_THREE + [COLUMNS] and nac.columns() == 2
    assert "side columns away" in nac.state.read_text()
    left, right = ((tmp_path / "run" / "qml" / f"{side}WHDScreenUILogicZ5.qml").read_text() for side in "LR")
    for text in (left, right):  # both come back under the main menu
        assert "aafsHide: aafsSmall && !aafsMenu" in text and text.count("{") == text.count("}")
    assert "groupTemperature" in left and "groupTemperature" not in right
    assert "groupTime" in right and "groupTime" not in left

    nac.conf.write_text("FULLSCREEN=1\nTEMPERATURE=1\nTEMP_X=1500\n")  # read by the QML: no restart
    assert nac.run().returncode == 0
    assert nac.restarts() == [] and nac.columns() == 2

    nac.conf.write_text("FULLSCREEN=0\n")
    assert nac.run().returncode == 0
    assert nac.restarts() == ALL_THREE + [COLUMNS] and nac.columns() == 0


@needs_sh
def test_64_leaves_other_side_columns_alone(tmp_path):
    nac = Nac(tmp_path)
    # QML other than the one this was made for: left alone, the full screen still on
    (nac.qml / "RWHDScreenUILogicZ5.qml").write_text("Item {\n    width: 320\n}\n", newline="\n")
    nac.conf.write_text("FULLSCREEN=1\n")
    assert nac.run().returncode == 0
    assert nac.restarts() == ALL_THREE and nac.columns() == 0
    assert nac.state.read_text().startswith("on:") and "not the QML this was made for" in nac.state.read_text()


@needs_sh
def test_64_other_firmware_or_missing_library_stays_off(tmp_path):
    nac = Nac(tmp_path)
    nac.conf.write_text("FULLSCREEN=1\n")
    nac.hmi.write_bytes(b"\x7fELF hmi 44.07")
    r = nac.run()
    assert r.returncode == 0 and nac.restarts() == [] and not nac.mounted()
    assert "isn't from a firmware this was made for" in nac.state.read_text()
    nac.hmi.write_bytes(b"\x7fELF hmi 42.01")
    nac.lib.unlink()
    nac.run()
    assert nac.restarts() == [] and "missing" in nac.state.read_text()


@needs_sh
def test_manager_requires_both_patches_in_latest_report(tmp_path):
    nac = Nac(tmp_path)
    (tmp_path / "proc/100/maps").write_text("libnac-aafs.so\n")
    command = af.status_command().replace("/proc/", "$T/proc/").replace(af.LOG, "$T/log")
    script = tmp_path / "status.sh"
    script.write_text(command + "\n", newline="\n")
    good = "pid=100 patched 0x123 fallbacks=already firmware=42.03.33.42\n"
    for report, expected in [(good, "100"), (good + "pid=100 patched 0x123 fallbacks=mismatch\n", "")]:
        (tmp_path / "log").write_text(report, newline="\n")
        result = subprocess.run([SH, script.as_posix()], env=nac.env, capture_output=True, text=True, check=True)
        assert af.parse_status(result.stdout).patched_pid == expected


@needs_sh
@pytest.mark.parametrize("failure", ["broken", "partial"])
def test_64_undoes_a_build_that_does_not_patch(tmp_path, failure):
    nac = Nac(tmp_path)
    nac.conf.write_text("FULLSCREEN=1\n")
    (tmp_path / failure).write_text("")
    r = nac.run()
    assert r.returncode == 1
    assert nac.restarts() == ALL_THREE + ALL_THREE  # on, then undone (the columns never touched)
    assert nac.columns() == 0
    assert not nac.mounted() and not nac.dropin.exists()
    assert nac.failed.read_text().strip() == hashlib.sha256(nac.lib.read_bytes()).hexdigest()
    assert "mismatch" in nac.state.read_text()
    nac.run()  # the same build isn't tried again
    assert nac.restarts() == [] and "didn't stay up" in nac.state.read_text()
    nac.failed.unlink()  # the manager's apply forgets it
    (tmp_path / failure).unlink()
    assert nac.run().returncode == 0 and nac.state.read_text().startswith("on:")


# --- the Tasks -------------------------------------------------------------------------

def test_tasks_are_wired():
    import nac_manager.app  # noqa: F401  registers the actions
    from nac_manager.tasks import coerce_values, get_task
    from nac_manager.tui.task_navigation import APP_GROUPS, TEXT

    assert APP_GROUPS["aafs"] == ("aafs_install", "aafs_settings", "aafs_remove")
    assert all(t in TEXT for t in APP_GROUPS["aafs"])
    assert get_task("aafs_install").steps[0].action_id == "aafs_install"
    settings = get_task("aafs_settings")
    values, errors = coerce_values(settings, {"fullscreen": True, "temperature": True, "temp_x": "1500"})
    assert errors == {}
    plan = settings.plans(values, None)[0][1]  # type: ignore[arg-type]
    for line in ("FULLSCREEN=1", "TEMPERATURE=1", "TEMP_X=1500", "TEMP_Y=36"):
        assert any(line in c for c in plan.nac_commands)
    assert get_task("aafs_remove").steps[0].action_id == "aafs_remove"


def test_settings_are_read_from_the_nac():
    from nac_manager.actions.aafs import load_settings_values
    from nac_manager.models import CommandResult

    class Runner:
        def __init__(self, out):
            self.out = out

        def run(self, *a, **k):
            return CommandResult(command="", stdout=self.out, exit_code=0)

    defaults = {"fullscreen": False, "temperature": False, "temp_x": 1670, "temp_y": 36}
    assert load_settings_values(Runner("AF_CONF\nFULLSCREEN=1\nTEMP_X=7\n"))[0] == {
        **defaults, "fullscreen": True, "temp_x": 7}
    assert load_settings_values(Runner("AF_CONF\n"))[0] == defaults
    values, note = load_settings_values(Runner("AF_NO_CONF\n"))
    assert values is None and "defaults" in note
