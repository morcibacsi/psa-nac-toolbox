"""The outside temperature over Android Auto (nac/apps/aatemp, docs/research/AA_FULLSCREEN.md).
This module knows the settings file and the commands to install, apply and remove it.

On the NAC:
    /Data/mnt-wt/custom/start.d/67-aatemp.sh      800x480: the box in Android Auto's window, and the
                                                  temperature for it from the CAN frame 0x0F6
    /Data/mnt-wt/custom/share/aatemp/column.qml   1920x720 with full screen: the box, drawn by the
                                                  NAC's left side column (64-aafs.sh loads it)
    /Data/mnt-wt/custom/etc/aatemp.conf           the settings, the same for both
    /Data/mnt-wt/custom/share/aatemp/settings     what the NAC settings page shows
    /tmp/nac-aatemp.state                         67-aatemp.sh's last result
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from nac_manager.shell.quoting import shell_quote

CUSTOM = "/Data/mnt-wt/custom"
START = f"{CUSTOM}/start.d/67-aatemp.sh"
CONF = f"{CUSTOM}/etc/aatemp.conf"
COLUMN = f"{CUSTOM}/share/aatemp/column.qml"
DESCRIPTION = f"{CUSTOM}/share/aatemp/settings"
STATE = "/tmp/nac-aatemp.state"
RUN = "/run/nac-aatemp"
START_LOG = "/tmp/nac-custom/67-aatemp.log"

HELP = {
    "ENABLED": "1 = show it (on 1920x720 only with Android Auto full screen)",
    "X": "its left edge, screen pixels; 0 = automatic",
    "Y": "its top edge, screen pixels; 0 = automatic",
    "FAHRENHEIT": "1 = in Fahrenheit (1920x720 always follows the NAC's own unit)",
}
KEYS = tuple(HELP)
LIMITS = {"ENABLED": 1, "X": 1900, "Y": 700, "FAHRENHEIT": 1}
SWITCHES = tuple(key for key in KEYS if LIMITS[key] == 1)


@dataclass
class AatempSettings:
    ENABLED: int = 0
    X: int = 0
    Y: int = 0
    FAHRENHEIT: int = 0

    def errors(self) -> dict[str, str]:
        return {key: "0 or 1" if key in SWITCHES else f"0 to {top}"
                for key, top in LIMITS.items() if not 0 <= getattr(self, key) <= top}


def render_conf(s: AatempSettings) -> bytes:
    lines = [
        "# The outside temperature over Android Auto, on 800x480 and on 1920x720 with full screen.",
        "# Applied at every boot by start.d/67-aatemp.sh. X, Y and FAHRENHEIT are used within 10 s;",
        "# after changing ENABLED: sh /Data/mnt-wt/custom/start.d/67-aatemp.sh",
        "",
    ]
    for key in KEYS:
        line = f"{key}={getattr(s, key)}"
        lines.append(f"{line:<18} # {HELP[key]}")
    return ("\n".join(lines) + "\n").encode()


def parse_conf(text: str) -> AatempSettings:
    """As the script and the QML read it: the last valid line wins, a value over its limit
    is the default."""
    s = AatempSettings()
    for line in text.splitlines():
        m = re.fullmatch(r"\s*([A-Z]+)\s*=\s*([0-9]+)\s*(#.*)?", line)
        if m and m[1] in KEYS:
            setattr(s, m[1], int(m[2]) if int(m[2]) <= LIMITS[m[1]] else 0)
    return s


# --- commands run on the NAC ---------------------------------------------------------

def read_conf_command() -> str:
    c = shell_quote(CONF)
    return f"if [ -f {c} ]; then echo AT_CONF; cat {c}; else echo AT_NO_CONF; fi"


def parse_read_conf(output: str) -> AatempSettings | None:
    lines = [line.rstrip() for line in output.splitlines()]
    if "AT_CONF" not in lines:
        return None
    return parse_conf("\n".join(lines[lines.index("AT_CONF") + 1:]))


def apply_command() -> str:
    """Run 67-aatemp.sh now. Prints its result; it restarts nothing."""
    s = shell_quote(START)
    return (f"[ -f {s} ] && mkdir -p /tmp/nac-custom && sh {s} > {shell_quote(START_LOG)} 2>&1; "
            f'[ -f {s} ] && echo "AT_STATE=$(cat {shell_quote(STATE)})"')


def parse_state(output: str) -> str | None:
    """67-aatemp.sh's last result, None when the script isn't on the NAC."""
    return next((line.strip().split("=", 1)[1] for line in output.splitlines()
                 if line.strip().startswith("AT_STATE=")), None)


def remove_command(keep_settings: bool = True) -> str:
    """Switch it off (67 with ENABLED=0 takes the box away) and delete the files."""
    c, s = shell_quote(CONF), shell_quote(START)
    files = [START, COLUMN, DESCRIPTION, STATE] + ([] if keep_settings else [CONF])
    return (f"if [ -f {s} ]; then [ -f {c} ] && cp {c} {c}.keep; echo ENABLED=0 > {c}; sh {s} > /dev/null 2>&1; "
            f"[ -f {c}.keep ] && mv -f {c}.keep {c} || rm -f {c}; fi; "
            f"rm -f {' '.join(shell_quote(f) for f in files)} {s}.bak; rm -rf {RUN}; "
            f"rmdir {shell_quote(DESCRIPTION.rsplit('/', 1)[0])} 2>/dev/null; echo AT_REMOVED")
