#!/usr/bin/env python3
"""Our display signals through each firmware's own SensorFramework, in the emulator.

    python tools/emulator_signals.py --host USER@IP [--key FILE] [VERSION ...]
    python tools/emulator_signals.py --host USER@IP [--key FILE] --add FOLDER [FOLDER ...]

Runs on a Linux machine with psa-nac-emulator in ~/emulator, which starts a
firmware's SensorFramework under QEMU with a simulated car. For every firmware in
~/firmware/<version> (or only the VERSIONs given) this sends the media text, a turn,
the pop-up, lanes and speed limits with nac/prebuilt/nac-clustertest and compares the
CAN frames the firmware makes with the ones 42.01.72.32 makes. Exits with 1 when one
differs. It says nothing about what a display draws from them.

--add copies an unpacked firmware there first. One unpacked on Windows has its links as
small files with the target's name in them and no execute permissions: both are put right
in the copy. NAC_EMULATOR and NAC_EMULATOR_KEY can stand in for --host and --key.
See docs/research/FIRMWARE_FILES.md, "Display signal numbers".
"""

from __future__ import annotations

import argparse
import io
import os
import posixpath
import re
import shlex
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLUSTERTEST = ROOT / "nac" / "prebuilt" / "nac-clustertest"
SIGMAP = ROOT / "nac" / "apps" / "appserver" / "src" / "sigmap.c"
VERSION = re.compile(r"NAC_SOC_SYS_(\d+(?:\.\d+){3})")

TURN = "--picto 13 --meters 300 --street 'Test street'"
POPUP = TURN + " --bar 5 --junction 4"
WRONG = "wrong number"

# (name, nac-clustertest's arguments, the frames 42.01.72.32 made from them). {limit} is the speed
# limit's signal and {wrong} an offset that isn't the firmware's: its frames must not be the right ones.
STEPS = [
    ("no limit", "--sig {limit}=ff", ["1e9 ffff0000ffff0000"]),
    (WRONG, "--offset {wrong} --text 'EMU TITLE' --artist 'EMU ARTIST'", None),
    ("media", "--text 'EMU TITLE' --artist 'EMU ARTIST'",
     ["328 2600ffffffff454d55205449544c45202d20454d5520415254495354"]),
    ("turn", TURN + " --dest 12000 --eta 12:21",
     ["169 8d3fff000c007315", "229 81546573742073747265657400"]),
    ("pop-up", POPUP,
     ["169 8d3fff3fff0077ff", "229 6e1f0201000000546573742073747265657400", "3a1 2e1f020100000000"]),
    ("lanes", POPUP + " --lanes '4,1,5*'",
     ["169 8d3fff3fff0077ff", "229 6e1f0201000000546573742073747265657400",
      "229 c011cb8111001f710000000000000000000000000000000000", "3a1 2e1f020100000000"]),
    ("guidance ended", "--picto -1",
     ["169 003fff3fffffffff", "229 5b00000000000000", "229 c0111111110000f80000000000000000000000000000000000",
      "229 8000", "3a1 1a00000000000000"]),
    ("limit 50", "--sig {limit}=32", ["1e9 ff320000ffff0000"]),
    ("limit 90", "--sig {limit}=5a", ["1e9 ff5a0000ffff0000"]),
]

# In ~/run on the machine. bwrap gives the car its own /tmp, where SensorFramework's socket is:
# nsenter puts nac-clustertest in there too.
SCRIPT = r"""#!/bin/bash
v=$1; run=$HOME/run/$v; rootfs=$HOME/firmware/$v
rm -rf "$run"; mkdir -p "$run"
cd "$HOME/emulator" || exit 1
ROOTFS=$rootfs CLIMD= setsid car/virtual-sf.sh "$run.sock" --run-dir "$run" < /dev/null > "$run/out.log" 2>&1 &
car=$!
trap 'kill -TERM $car 2> /dev/null; wait $car' EXIT
for _ in {1..80}; do [ -e "$run/ready" ] && break; kill -0 $car 2> /dev/null || break; sleep 0.5; done
[ -e "$run/ready" ] || { echo "SensorFramework didn't start:"; tail -n 5 "$run/sf.log" "$run/out.log"; exit 1; }
sleep 3
export DBUS_SYSTEM_BUS_ADDRESS=unix:path=$run/sysbus
step() {
    before=$(wc -l < "$run/bsi.log")
    out=$(nsenter -t "$(cat "$run/sf.pid")" -U -m --preserve-credentials qemu-arm-static -L "$rootfs" \
        -cpu cortex-a9 "$HOME/run/nac-clustertest" "$@" 2>&1 < /dev/null)
    sleep 1.5
    echo "## $(tail -n 1 <<< "$out")"
    tail -n +$((before + 1)) "$run/bsi.log" | sed -n 's/^[0-9.]* tx 0x//p'
}
"""


# --- copying a firmware ------------------------------------------------------

def link_target(root: Path, path: Path) -> str | None:
    """What a small file stands for when it was a link, else None. Absolute targets come back
    relative: QEMU would look for them on the machine itself, not in the firmware."""
    if path.is_symlink():
        text = os.readlink(path).replace("\\", "/")
    else:
        if not 0 < path.stat().st_size < 256:
            return None
        data = path.read_bytes()
        if re.search(rb"[^!-~]", data) or data[:1] in b"#<{[":
            return None
        text = data.decode("ascii")
    here = posixpath.dirname(path.relative_to(root).as_posix())
    inside = posixpath.normpath(text.lstrip("/") if text.startswith("/") else posixpath.join(here, text))
    try:
        there = inside not in (".", path.relative_to(root).as_posix()) and (root / inside).exists()
    except OSError:  # not a file name on Windows
        there = False
    if there:
        return posixpath.relpath(inside, here or ".") if text.startswith("/") else text
    # links to what exists only on a running NAC (/var/run/..., /dev/null)
    return text if path.is_symlink() or (len(text) > 3 and text.startswith(("/", "../", "./"))) else None


def pack(root: Path, out) -> None:
    """The firmware as a tar, with its links and permissions"""
    with tarfile.open(fileobj=out, mode="w|", format=tarfile.GNU_FORMAT) as tar:
        def folder(name: str) -> None:
            info = tarfile.TarInfo(name)
            info.type, info.mode = tarfile.DIRTYPE, 0o755
            tar.addfile(info)

        for name in ("dev", "proc", "run", "tmp"):
            if not (root / name).exists():
                folder(name)
        for at, folders, files in os.walk(root):
            for name in sorted(folders + files):
                path = Path(at, name)
                info = tarfile.TarInfo(path.relative_to(root).as_posix())
                if path.is_dir() and not path.is_symlink():
                    folder(info.name)
                    continue
                info.mtime = int(path.lstat().st_mtime)
                if target := link_target(root, path):
                    info.type, info.linkname = tarfile.SYMTYPE, target
                    tar.addfile(info)
                    continue
                data = path.read_bytes()
                info.size = len(data)
                info.mode = 0o755 if data[:4] == b"\x7fELF" or data[:2] == b"#!" else 0o644
                tar.addfile(info, io.BytesIO(data))


def firmware_version(root: Path) -> str:
    try:
        found = VERSION.search((root / "etc" / "os-release").read_text(encoding="utf-8", errors="replace"))
    except OSError:
        found = None
    if not found:
        raise SystemExit(f"{root}: etc/os-release doesn't say which firmware this is")
    return found[1]


# --- testing -----------------------------------------------------------------

def signal_map(text: str) -> dict[str, tuple[int, int]]:
    """sigmap.c's lines: version -> (added to the speed limit's signal, to those from 900 up)"""
    rows = re.findall(r'\{"([\d.]+)",\s*(\d+),\s*(\d+),\s*(\d+),\s*(\w+)\}', text)
    return {version: (int(limit), int(high)) for version, _, limit, high, _ in rows}


def script(limit: int, high: int) -> str:
    return SCRIPT + "".join(f"step {args.format(limit=154 + limit, wrong=high + 1)}\n" for _, args, _ in STEPS)


def same(frame: str) -> str:
    """0x1E9 without the two bits after the second camera icon: a signal of its own on 44.07
    (161), 2 there from the start. Nothing of ours."""
    can_id, data = frame.split()
    if can_id == "1e9":
        d = bytearray.fromhex(data)
        d[3] &= 0xFC
        data = d.hex()
    return f"{can_id} {data}"


def check(output: str) -> list[str]:
    """What is wrong in the script's output"""
    blocks = [b.splitlines() for b in re.split(r"^## ", output, flags=re.M)[1:]]
    if len(blocks) != len(STEPS):
        return [output.strip() or "no answer"]
    right = next(frames for name, _, frames in STEPS if name == "media")
    bad = []
    for (name, _, frames), (said, *got) in zip(STEPS, blocks):
        got = [same(f) for f in got]
        if frames is None:
            if got == right:
                bad.append(f"{name}: made the right frame all the same, so this test shows nothing")
        elif "ACCEPTED" not in said:
            bad.append(f"{name}: {said}")
        elif got != frames:
            bad.append(f"{name}: made {', '.join(got) or 'no frame'}\n    instead of {', '.join(frames)}")
    return bad


class Machine:
    def __init__(self, host: str, key: str | None) -> None:
        sys.path.insert(0, str(ROOT / "manager" / "src"))
        from nac_manager.nac_ssh import NacSsh
        self.argv = [NacSsh.find_ssh(), "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
                     "-o", "StrictHostKeyChecking=accept-new"]
        if key:
            self.argv += ["-i", str(Path(key).expanduser()), "-o", "IdentitiesOnly=yes"]
        self.argv.append(host)

    def run(self, command: str, data: bytes = b"", check: bool = True) -> str:
        p = subprocess.run([*self.argv, command], input=data, capture_output=True)
        out = p.stdout.decode(errors="replace")
        if check and p.returncode:
            raise SystemExit(f"{command[:80]}: failed ({p.returncode})\n{out}{p.stderr.decode(errors='replace')}")
        return out

    def add(self, root: Path) -> str:
        version = firmware_version(root)
        at = f"~/firmware/{version}"
        if self.run(f"mkdir -p ~/firmware; [ ! -e {at} ] || echo there").strip():
            raise SystemExit(f"{version} is there already: delete {at} on the machine to copy it again")
        # under another name until it is complete
        p = subprocess.Popen([*self.argv, f"rm -rf {at}.new && mkdir {at}.new && tar -xf - -C {at}.new"],
                             stdin=subprocess.PIPE)
        try:
            pack(root, p.stdin)
            p.stdin.close()
        except OSError:  # it stopped reading: its exit code says so
            pass
        if p.wait():
            raise SystemExit(f"{version}: the copy failed")
        self.run(f"mv {at}.new {at}")
        return version


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("version", nargs="*", help="only these firmwares; all on the machine otherwise")
    ap.add_argument("--host", default=os.environ.get("NAC_EMULATOR"), help="USER@IP of the emulator's machine")
    ap.add_argument("--key", default=os.environ.get("NAC_EMULATOR_KEY"), help="SSH key for it")
    ap.add_argument("--add", nargs="+", type=Path, metavar="FOLDER", help="copy these unpacked firmwares there first")
    args = ap.parse_args(argv)
    if not args.host:
        ap.error("pass --host, or set NAC_EMULATOR")
    vm = Machine(args.host, args.key)
    versions = list(args.version)
    for folder in args.add or []:
        print(f"copying {folder} ...", flush=True)
        versions.append(vm.add(folder))
    there = vm.run("ls ~/firmware").split()
    there = [v for v in there if not v.endswith(".new")]
    if missing := [v for v in versions if v not in there]:
        ap.error(f"not on the machine: {', '.join(missing)}")
    maps = signal_map(SIGMAP.read_text(encoding="utf-8"))
    vm.run("mkdir -p ~/run && cat > ~/run/nac-clustertest && chmod +x ~/run/nac-clustertest", CLUSTERTEST.read_bytes())
    failed = 0
    for version in versions or there:
        if version not in maps:
            bad = [f"no line in {SIGMAP.name}: run tools/firmware_tables.py on it"]
        else:
            name = shlex.quote(version)
            bad = check(vm.run(f"cat > ~/run/{name}.sh && bash ~/run/{name}.sh {name}",
                               script(*maps[version]).encode(), check=False))
        failed |= bool(bad)
        print(f"{version}: " + ("the same frames as 42.01.72.32" if not bad else "DIFFERENT"), flush=True)
        for line in bad:
            print(f"  {line}")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
