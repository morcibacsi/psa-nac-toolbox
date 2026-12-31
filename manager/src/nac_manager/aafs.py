"""Android Auto full screen: the phone's picture across the whole 1920x720
screen instead of a 1200-wide window (nac/apps/aafs/src/, docs/research/AA_FULLSCREEN.md).
This module knows the settings file and the commands to install, apply and
remove it.

On the NAC:
    /Data/mnt-wt/custom/bin/libnac-aafs.so    patches AndroidAutoApp's visible area as it starts
                                              (LD_PRELOAD, by a systemd drop-in in /run)
    /Data/mnt-wt/custom/start.d/64-aafs.sh    the cfg over /home/root, the drop-in and the
                                              restarts, at every boot; all undone when off
    /Data/mnt-wt/custom/etc/aafs.conf         the settings (the QML of the left side
                                              column reads the TEMP... ones itself)
    /Data/mnt-wt/custom/etc/aafs.failed       AndroidAutoApp didn't stay up with this build
    /Data/mnt-wt/custom/share/aafs/settings   what the NAC settings page shows
    /tmp/nac-aafs.state                       64-aafs.sh's last result
    /tmp/nac-aafs.log                         the library's report (one line per start)
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from nac_manager.shell.quoting import shell_quote

CUSTOM = "/Data/mnt-wt/custom"
LIB = f"{CUSTOM}/bin/libnac-aafs.so"
START = f"{CUSTOM}/start.d/64-aafs.sh"
CONF = f"{CUSTOM}/etc/aafs.conf"
FAILED = f"{CUSTOM}/etc/aafs.failed"
DESCRIPTION = f"{CUSTOM}/share/aafs/settings"
CLASH = f"{CUSTOM}/share/aafs/clash"  # run by the start script and nac-appserver
EARLY_UNIT = "/Data/mnt-wt/custom/share/aafs/nac-aafs.service"  # the step before the first start
COLUMNS_UNIT = f"{CUSTOM}/share/aafs/nac-aafs-columns.service"  # the same for the side columns
COLUMNS_EARLY = f"{CUSTOM}/share/aafs/columns-early.sh"
DROPIN = "/run/systemd/system/ovip-sys-connsrv-androidauto.service.d/50-aafs.conf"
HOME = "/home/root"
COLUMNS_DIR = "/media/datastore/ui/HMIApplications/UIFramework/UIFwkApplications/HMIInternalApplication/qml/StatusBar"
STATE = "/tmp/nac-aafs.state"
LOG = "/tmp/nac-aafs.log"
START_LOG = "/tmp/nac-custom/64-aafs.log"

HELP = {
    "FULLSCREEN": "1 = Android Auto on the whole screen (switching restarts AndroidAutoApp and Bluetooth)",
    "TEMPERATURE": "1 = the outside temperature over Android Auto (full screen only; no restart)",
    "TEMP_X": "its left edge, screen pixels (0..1780); used when Android Auto is opened again",
    "TEMP_Y": "its top edge, screen pixels (0..668)",
}
KEYS = tuple(HELP)
RANGES = {"FULLSCREEN": (0, 1), "TEMPERATURE": (0, 1), "TEMP_X": (0, 1780), "TEMP_Y": (0, 668)}
SWITCHES = tuple(key for key in KEYS if RANGES[key] == (0, 1))


@dataclass
class AafsSettings:
    FULLSCREEN: int = 0
    TEMPERATURE: int = 0
    TEMP_X: int = 1670
    TEMP_Y: int = 36

    def errors(self) -> dict[str, str]:
        return {key: "0 or 1" if key in SWITCHES else f"{lo} to {hi}"
                for key, (lo, hi) in RANGES.items() if not lo <= getattr(self, key) <= hi}


def render_conf(s: AafsSettings) -> bytes:
    lines = [
        "# Android Auto full screen: the phone's picture across the whole screen.",
        "# Applied at every boot by start.d/64-aafs.sh (firmware 42.01.72.32 and 42.03 only). To apply a",
        "# change now: sh /Data/mnt-wt/custom/start.d/64-aafs.sh",
        "# Written by nac-uart-manager (Tasks > Android Auto full screen: settings); edits by hand are fine.",
        "",
    ]
    for key in KEYS:
        line = f"{key}={getattr(s, key)}"
        lines.append(f"{line:<18} # {HELP[key]}")
    return ("\n".join(lines) + "\n").encode()


def parse_conf(text: str) -> AafsSettings:
    """As the script and the QML read it: KEY=0|1 or a number, the last one wins, anything
    else keeps the default."""
    s = AafsSettings()
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("#") or "=" not in line:
            continue
        key, value = (x.strip() for x in line.split("=", 1))
        if key in SWITCHES and value[:1] in ("0", "1"):
            setattr(s, key, int(value[0]))
        elif key in KEYS and key not in SWITCHES and (number := re.match("[0-9]+", value)):
            setattr(s, key, min(int(number[0]), RANGES[key][1]))
    return s


@dataclass
class AafsStatus:
    installed: bool = False   # the library is there
    script: bool = False      # 64-aafs.sh is there
    mounted: bool = False     # the cfg is mounted over /home/root
    dropin: bool = False      # AndroidAutoApp's drop-in is there
    patched_pid: str = ""     # AndroidAutoApp's pid, if the library reported it patched
    columns: bool = False     # both side columns' copies are mounted
    failed: bool = False
    state: str = ""

    @property
    def anything_on(self) -> bool:
        return self.mounted or self.dropin or bool(self.patched_pid) or self.columns


# --- commands run on the NAC ---------------------------------------------------------

def read_conf_command() -> str:
    c = shell_quote(CONF)
    return f"if [ -f {c} ]; then echo AF_CONF; cat {c}; else echo AF_NO_CONF; fi"


def parse_read_conf(output: str) -> AafsSettings | None:
    lines = [line.rstrip() for line in output.splitlines()]
    if "AF_CONF" not in lines:
        return None
    return parse_conf("\n".join(lines[lines.index("AF_CONF") + 1:]))


def status_command() -> str:
    return (f"(c={CUSTOM}; "
            f"[ -f $c{LIB.removeprefix(CUSTOM)} ] && echo AF_INSTALLED; "
            f"[ -f $c{START.removeprefix(CUSTOM)} ] && echo AF_SCRIPT; "
            f"[ -f $c{FAILED.removeprefix(CUSTOM)} ] && echo AF_FAILED; "
            f"[ -f {shell_quote(DROPIN)} ] && echo AF_DROPIN; "
            f"grep -q ' {HOME} ' /proc/mounts && echo AF_MOUNTED; "
            # /proc/mounts has the real path (/media is a link)
            f'q=$(readlink -f {COLUMNS_DIR}); '
            'grep -qF " $q/LWHDScreenUILogicZ5.qml " /proc/mounts && '
            'grep -qF " $q/RWHDScreenUILogicZ5.qml " /proc/mounts && echo AF_COLUMNS; '
            "p=$(pidof AndroidAutoApp | cut -d' ' -f1); "
            'grep -q libnac-aafs /proc/$p/maps && '
            f'grep "^pid=$p " {shell_quote(LOG)} | tail -n 1 | '
            'grep -qE "^pid=$p (patched|already) [^ ]+ fallbacks=(patched|already)( |$)" && echo "AF_PATCHED=$p"; '
            f'echo "AF_STATE=$(cat {shell_quote(STATE)})") 2>/dev/null')


def parse_status(output: str) -> AafsStatus:
    st = AafsStatus()
    flags = {"AF_INSTALLED": "installed", "AF_SCRIPT": "script", "AF_FAILED": "failed",
             "AF_DROPIN": "dropin", "AF_MOUNTED": "mounted", "AF_COLUMNS": "columns"}
    for line in output.splitlines():
        line = line.strip()
        if line in flags:
            setattr(st, flags[line], True)
        elif line.startswith("AF_PATCHED="):
            st.patched_pid = line.split("=", 1)[1]
        elif line.startswith("AF_STATE="):
            st.state = line.split("=", 1)[1]
    return st


def apply_command(retry_failed: bool = True) -> str:
    """Run 64-aafs.sh now (it restarts only on a change).
    *retry_failed*: forget a build marked as failed first."""
    forget = f"rm -f {shell_quote(FAILED)}; " if retry_failed else ""
    return (f"{forget}mkdir -p /tmp/nac-custom && "
            f"sh {shell_quote(START)} > {shell_quote(START_LOG)} 2>&1; "
            "echo AF_APPLIED")


def remove_command(keep_settings: bool = True) -> str:
    """Switch it off (64 with FULLSCREEN=0 undoes everything) and delete the files."""
    c, s = shell_quote(CONF), shell_quote(START)
    files = [LIB, START, FAILED, DESCRIPTION, CLASH, EARLY_UNIT, COLUMNS_UNIT, COLUMNS_EARLY]
    files += [] if keep_settings else [CONF]
    return (f"if [ -f {s} ]; then [ -f {c} ] && cp {c} {c}.keep; "
            f"printf 'FULLSCREEN=0\\n' > {c}; sh {s} > {shell_quote(START_LOG)} 2>&1; "
            f"sh {s} --unhook; [ -f {c}.keep ] && mv -f {c}.keep {c} || rm -f {c}; fi; "
            f"rm -f {' '.join(shell_quote(f) for f in files)} {s}.bak {shell_quote(STATE)}; "
            f"rmdir {shell_quote(DESCRIPTION.rsplit('/', 1)[0])} 2>/dev/null; "
            "echo AF_REMOVED")
