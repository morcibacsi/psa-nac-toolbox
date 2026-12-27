"""The NAC's start page (coding value URL_PSA): read it, and set it on-device.

URL_PSA (zone 0x110, bytes 100-199) is the browser's start page. It lives in
the NAC's *secured* persistence store, so a plain pclKeyWriteData is refused
(UPDATE_NOT_ALLOWED, -9) -- unless the GENIVI NodeStateManager session
"DiagnosisSession" is Active. The diagnostic stack flips that session after a
UDS security-access unlock; but NodeStateManager's SetSessionState lets any
client set a registered session's state (the owner string is not checked for
it), so we open that window ourselves, write the key with nac-urlpsa -w, and
restore the session to how it was -- no telecoding device, no seed/key, no
vuc_dia. See docs/research/SELF_TELECODING.md and URL_PSA_WRITE_TEST.md.

The write (nac-urlpsa -w) is a plain pclKeyWriteData and persists across a
clean reboot (verified on the bench 2026-12-27). The session is restored even
if the write fails, because the restore runs as the next command regardless.
"""

from __future__ import annotations

from dataclasses import dataclass

from nac_manager.shell.quoting import shell_quote

URLPSA_BIN = "/Data/mnt-wt/custom/bin/nac-urlpsa"
APP = "ovip-sys-brw-webbrowser"          # a PCL app name with a resource table
FIELD_BYTES = 100                        # URL_PSA is a fixed 100-byte field

BUS = "DBUS_SYSTEM_BUS_ADDRESS=unix:path=/run/dbus/system_bus_socket"

# The secured store's write gate: this NSM session must be Active to write.
NSM_DEST = "org.genivi.NodeStateManager"
NSM_OBJ = "/org/genivi/NodeStateManager/Consumer"
NSM_IFACE = "org.genivi.NodeStateManager.Consumer"
SESSION = "DiagnosisSession"
OWNER = "nac-manager"                    # recorded by NSM, not checked for this session
SEAT = 1                                 # NsmSeat_Driver (seat 0 -> WrongSession here)
ACTIVE = 2                               # NsmSessionState_Active: the write-allowed state


def check_url(url: str) -> str:
    """Why *url* can't be stored as the start page ("" = it can)."""
    if not url.strip():
        return "URL missing"
    if any(c in url for c in "\r\n\0"):
        return "URL must be one line"
    if any(ord(c) < 0x20 or ord(c) > 0x7e for c in url):
        return "URL must be printable ASCII (the field holds 100 bytes of ASCII)"
    if len(url) > FIELD_BYTES:
        return f"URL too long (max {FIELD_BYTES} characters, got {len(url)})"
    if ":" not in url:
        return "URL needs a scheme, e.g. http://, https://, data:, file://"
    return ""


def read_command() -> str:
    """Prints nac-urlpsa's read output: URLPSA_KIND=, [URLPSA_HOST=], [URLPSA_PORT=],
    URLPSA_URL=, or URLPSA_ERROR=."""
    return f"{BUS} {shell_quote(URLPSA_BIN)} -a {shell_quote(APP)} 2>&1"


def write_command(url: str) -> str:
    """One shell command: read the current DiagnosisSession state, make it Active,
    write URL_PSA with nac-urlpsa -w, restore the session to what it was (always),
    then read the value back. Prints SP_SESSION_WAS=, SP_ACTIVATE=, then the
    nac-urlpsa write output (URLPSA_WROTE= or URLPSA_ERROR=), SP_RESTORE=, and
    the read-back (URLPSA_* lines)."""
    bin_, u, app = shell_quote(URLPSA_BIN), shell_quote(url), shell_quote(APP)
    first = "head -n1 | cut -d' ' -f2"
    n = f'dbus-send --system --dest={NSM_DEST} --print-reply {NSM_OBJ} {NSM_IFACE}'
    return (
        f"export {BUS}; "
        f"s0=$({n}.GetSessionState string:{SESSION} int32:{SEAT} 2>/dev/null "
        f"| grep -o 'int32 -*[0-9]*' | {first}); "
        'case "$s0" in ""|*[!0-9-]*) s0=1 ;; esac; echo "SP_SESSION_WAS=$s0"; '
        f"a=$({n}.SetSessionState string:{SESSION} string:{OWNER} int32:{SEAT} int32:{ACTIVE} 2>&1 "
        f"| grep -o 'int32 -*[0-9]*' | {first}); "
        'echo "SP_ACTIVATE=$a"; '
        f'if [ "$a" = "1" ]; then {bin_} -w {u} -a {app} 2>&1; '
        'else echo "URLPSA_ERROR=could not activate DiagnosisSession (SetSessionState err=$a)"; fi; '
        f"r=$({n}.SetSessionState string:{SESSION} string:{OWNER} int32:{SEAT} int32:$s0 2>&1 "
        f"| grep -o 'int32 -*[0-9]*' | {first}); "
        'echo "SP_RESTORE=$r"; '
        f"{bin_} -a {app} 2>&1"
    )


@dataclass
class WriteResult:
    wrote: int = 0
    session_was: int | None = None
    activated: bool = False
    restored: bool = False
    url_after: str = ""
    kind_after: str = ""
    error: str = ""


def parse_write(output: str) -> WriteResult:
    """Read write_command()'s output into a WriteResult."""
    r = WriteResult()
    out = output.replace("\r\n", "\n")
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("SP_SESSION_WAS="):
            v = line.split("=", 1)[1]
            r.session_was = int(v) if v.lstrip("-").isdigit() else None
        elif line.startswith("SP_ACTIVATE="):
            r.activated = line.split("=", 1)[1] == "1"
        elif line.startswith("SP_RESTORE="):
            r.restored = line.split("=", 1)[1] == "1"
        elif line.startswith("URLPSA_WROTE="):
            v = line.split("=", 1)[1]
            r.wrote = int(v) if v.isdigit() else 0
        elif line.startswith("URLPSA_URL="):
            r.url_after = line.split("=", 1)[1]
        elif line.startswith("URLPSA_KIND="):
            r.kind_after = line.split("=", 1)[1]
        elif line.startswith("URLPSA_ERROR=") and not r.error:
            r.error = line.split("=", 1)[1]
    if not r.error:
        if not r.activated:
            r.error = "could not open the DiagnosisSession write window"
        elif r.wrote != FIELD_BYTES:
            r.error = "the write did not report success"
    return r
