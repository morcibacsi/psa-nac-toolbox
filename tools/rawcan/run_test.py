"""Can the NAC put 0x268 (the camera's speed limit) on the bus? Bench test.

    python tools/rawcan/run_test.py PATH_TO_nac-rawcan [--nac IP] [--bridge IP]

Sends two raw frames to /dev/vuc_can with nac-rawcan (rawcan.c) and watches the
bus through the bridge (/slcan, listen-only):

1. 10 s baseline. Stops if 0x169 is missing or 0x268 is there already.
2. 0x169 "turn right, 100 m", the control: the NAC sends this ID normally.
   Then its baseline value again. Stops if the control didn't reach the bus.
3. 0x268 with 50 km/h, then with no limit (FF), as the VUC may keep repeating it.

nac-rawcan also reports whether each frame went over the link to the VUC and was
acknowledged. Everything is written to rawcan-<time>.log in the current folder.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "manager" / "src"))
from nac_manager.bridge import WebSocket  # noqa: E402
from nac_manager.nac_ssh import NacSsh  # noqa: E402

RIGHT_100M = "87 3F FF 3F FF 00 57 FF"
LIMIT_50 = "32 10 00 00 00 00 00 00"
NO_LIMIT = "FF 10 00 00 00 00 00 00"


def parse(line: str) -> tuple[int, str] | None:
    """tIIILDD.. (a timestamp may follow) -> (ID, "DD DD")"""
    try:
        if line[:1] != "t":
            return None
        n = int(line[4], 16)
        data = line[5:5 + 2 * n]
        if len(data) != 2 * n:
            return None
        return int(line[1:4], 16), bytes.fromhex(data).hex(" ").upper()
    except (ValueError, IndexError):
        return None


class Bus:
    def __init__(self, host: str) -> None:
        self.frames: list[tuple[float, int, str]] = []
        self.error: str | None = None
        self.ws = WebSocket(host, "/slcan?bus=dst", timeout=10)
        self.ws._send(0x1, b"L\r")
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        rest = ""
        try:
            while (m := self.ws.recv()) is not None:
                *lines, rest = (rest + (m.decode() if isinstance(m, bytes) else m)).split("\r")
                for f in map(parse, lines):
                    if f:
                        self.frames.append((time.time(), *f))
            self.error = "the bridge closed the connection"
        except Exception as e:  # shown by seen()
            self.error = repr(e)

    def seen(self, can_id: int, since: float) -> list[tuple[float, str]]:
        if self.error:
            raise SystemExit(f"capture stopped: {self.error}")
        return [(t, d) for t, i, d in self.frames if i == can_id and t >= since]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("program", type=Path)
    ap.add_argument("--nac", default="192.168.100.29")
    ap.add_argument("--bridge", default="192.168.100.15")
    args = ap.parse_args()
    log = open(f"rawcan-{time.strftime('%Y%m%d-%H%M%S')}.log", "w", encoding="utf-8")

    def say(text: str) -> None:
        line = f"{time.strftime('%H:%M:%S')} {text}"
        print(line, flush=True)
        log.write(line + "\n")
        log.flush()

    ssh_argv = [NacSsh.find_ssh(), "-p", "2222", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                "-o", "LogLevel=ERROR", "-o", "ConnectTimeout=10", f"root@{args.nac}"]

    def ssh(command: str, data: bytes = b"") -> str:
        p = subprocess.run([*ssh_argv, command], input=data, capture_output=True, timeout=60)
        out = (p.stdout + p.stderr).decode(errors="replace").strip()
        if p.returncode:
            raise SystemExit(f"NAC: exit {p.returncode}: {out}")
        return out

    def send(can_id: str, data: str, wait: float) -> list[tuple[float, str]]:
        t = time.time()
        for line in ssh(f"/tmp/nac-rawcan {can_id} {data}").splitlines():
            say("  NAC " + line)
        time.sleep(wait)
        got = bus.seen(int(can_id, 16), t)
        say(f"0x{can_id} on the bus: " + (", ".join(f"+{x - t:.1f}s {d}" for x, d in got) or "nothing"))
        return got

    ssh("cat > /tmp/nac-rawcan && chmod 755 /tmp/nac-rawcan", args.program.read_bytes())
    say("NAC: " + ssh("uptime; pidof SensorFramework").replace("\n", " | SensorFramework "))
    bus = Bus(args.bridge)
    start = time.time()
    time.sleep(10)
    nav, cam = bus.seen(0x169, start), bus.seen(0x268, start)
    say(f"baseline: {len(bus.frames)} frames, 0x169 {len(nav)}, 0x268 {len(cam)}")
    if cam or not nav:
        say("STOP: 0x268 is already on the bus" if cam else "STOP: the NAC's 0x169 isn't on the bus")
        return 1
    idle = nav[-1][1]
    say(f"0x169 before: {idle}")
    if idle == RIGHT_100M:
        say("STOP: 0x169 already has the test value")
        return 1

    try:
        control = False
        try:
            control = any(d == RIGHT_100M for _, d in send("169", RIGHT_100M, 8))
        finally:
            send("169", idle, 4)
        if not control:
            say("STOP: the control didn't reach the bus, so 0x268 would prove nothing")
            return 1
        try:
            result = any(d == LIMIT_50 for _, d in send("268", LIMIT_50, 10))
        finally:
            send("268", NO_LIMIT, 5)
        say("RESULT: 0x268 " + ("IS on the bus" if result else "is NOT on the bus, the control was"))
        say("NAC: SensorFramework " + ssh("pidof SensorFramework"))
        return 0
    finally:
        log.close()


if __name__ == "__main__":
    sys.exit(main())
