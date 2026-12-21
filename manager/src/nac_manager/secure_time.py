"""Read the NAC's secure time: the clock its update verifier checks certificates against.

nac-securetime (nac/tools/securetime/, see docs/development/SECURE_TIME_UPDATE_FIX.md)
reads it from the NAC's persistence. The installed program is used when there is one;
otherwise a copy goes to /tmp over SSH, so looking changes nothing that outlives a reboot.
"""

from __future__ import annotations

import re
from typing import Any

from nac_manager import remote_files

BIN = "/Data/mnt-wt/custom/bin/nac-securetime"
TMP_BIN = "/tmp/nac-securetime"
BUS = "DBUS_SYSTEM_BUS_ADDRESS=unix:path=/run/dbus/system_bus_socket"
MISSING = "SECURETIME_MISSING"
SELECT_BIN = f"clock={BIN}; [ -x \"$clock\" ] || clock={TMP_BIN}"
READ_COMMAND = (f'{SELECT_BIN}; if [ -x "$clock" ]; then {BUS} "$clock" -g; '
                f'else echo {MISSING}; fi')


def parse(output: str) -> str:
    """nac-securetime -g's output as text to show: the time in UTC, or why there is none."""
    m = re.search(r"^SECURETIME_NOW_ISO=(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)Z", output, re.MULTILINE)
    if m:
        return f"{m[1]} UTC"
    m = re.search(r"^SECURETIME_ERROR=(.+)", output, re.MULTILINE)
    return f"not read ({m[1].strip() if m else 'no answer from nac-securetime'})"


def read(runner: Any, *, include_seconds: bool = False) -> str:
    """The NAC's secure time as text to show, or why it can't be read."""
    r = runner.run(READ_COMMAND, timeout=10.0)
    if MISSING in r.stdout:
        try:
            data = remote_files.read(BIN)
        except FileNotFoundError:
            return "not read (nac-securetime isn't built yet: run tools/build_nac.py)"
        try:
            remote_files.copy(runner, TMP_BIN, data, "755", uploader=runner, binary=True)
        except remote_files.CopyError:
            return "not read (nac-securetime isn't on the NAC, and copying it needs SSH)"
        r = runner.run(READ_COMMAND, timeout=10.0)
    stamp = parse(r.stdout)
    if include_seconds and stamp.endswith(" UTC"):
        seconds = re.search(r"^SECURETIME_NOW=(\d+)\s*$", r.stdout, re.MULTILINE)
        if seconds:
            stamp += f" (Unix {seconds[1]})"
    return stamp
