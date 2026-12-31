"""A dump of the NAC for the PSA NAC Emulator (github.com/DrumSlayers/psa-nac-emulator).

The emulator's setup.sh reads a folder with these files (its docs/DUMP.md):
  system.tar              the files of the system and the settings
  <device>.part0000 ...   the raw content of a partition, cut every 256 MiB
  MD5SUMS                 "<md5>  <file>" for each of them
It needs mtd0, mmcblk1p1 and mmcblk1p2, and mmcblk1p3 for its whole-system mode. The
other partitions can be added: they are only a backup, the emulator doesn't read them.
report.txt (partition tables, versions) and dump-state.txt (below) are ours.

Two destinations:
  * this PC, over SSH: the NAC hashes each piece while it sends it, the PC compares.
    A lost connection is tried again, from the first missing piece.
  * a USB drive on the NAC: a job on the NAC writes to it, then reads everything back.
    It goes on without the PC; running the dump again follows it.

dump-state.txt says "unfinished" or "complete", and the ID of the NAC's eMMC: only an
unfinished dump of the same NAC is continued.

Devices are read from start to end, never with "dd skip=": the NAC's busybox has no
large file support, and beyond 4 GiB it silently copies other data (seen on the bench:
skip=4100 MiB returned what is at 4 MiB).

    python -m nac_manager.emulator_dump --list
    python -m nac_manager.emulator_dump                  # to backups/ on this PC
    python -m nac_manager.emulator_dump --usb [MOUNT]    # to a USB drive on the NAC
"""

from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import sys
import threading
import time
import zlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from nac_manager.backup import _INFO, CLEANUP, DEFAULT_BACKUP_DIR, BackupCancelled, BackupError, _mb, _sections
from nac_manager.backup_usb import UsbDrive, _file_sizes, find_usb_drives, pick_drive
from nac_manager.nac_ssh import DEFAULT_HOST, DEFAULT_PORT, NacSsh, SshError
from nac_manager.shell.quoting import shell_quote

MIB = 1024 * 1024
PIECE_MIB = 256
NEEDED = ("mtd0", "mmcblk1p1", "mmcblk1p2", "mmcblk1p3")
EXTRAS = ("mmcblk1boot0", "mmcblk1boot1", "mtd1", "mtd2")
HEADER_MIB = 16  # start of the eMMC with its partition table, one of the extras
MAPS = "mmcblk1p4"
TAR = "system.tar"
TAR_ESTIMATE = 700 * MIB  # for the progress; its size is known only at the end
TAR_RESERVE = 1200 * MIB  # for the check of the free space
TEMP = "piece.tmp"  # must not match <device>.part*, which the emulator joins
SUMS = "MD5SUMS"
STATE = "dump-state.txt"
PREFIX = "nac-dump-"
RETRIES = 5  # attempts in a row that bring no new piece
RETRY_SECONDS = 10.0
POLL_SECONDS = 2.0
LOST_SECONDS = 300.0
JOB = "/tmp/.nacdump"

Log = Callable[[str], None]


@dataclass(frozen=True)
class Piece:
    name: str
    device: str  # "" for system.tar
    at: int = 0  # MiB from the start of the device
    size: int = 0  # bytes; 0 for system.tar: not known before

    @property
    def count(self) -> int:
        return -(-self.size // MIB)


@dataclass
class Nac:
    sizes: dict[str, int]  # device name -> bytes
    folders: list[str]  # for system.tar, relative to /
    unit: str  # ID of the eMMC


@dataclass
class DumpResult:
    folder: Path | PurePosixPath
    files: int
    seconds: float


# --- What to copy ---------------------------------------------------------------

DISCOVER = (
    "echo @@mtd; cat /proc/mtd; "
    'echo @@blk; for d in /sys/class/block/mmcblk*; do echo "${d##*/} $(cat $d/size)"; done; '
    "echo @@unit; cat /sys/class/block/mmcblk1/device/cid; "
    # As the emulator's own script: /opt/oip/speech is mmcblk1p2, which has its image
    "echo @@folders; for d in /bin /boot /etc /home /lib /root /sbin /usr /var /Data/mnt-wt /opt/* /opt/oip/* "
    "/tmp/nacu06-usb.log; do case $d in /opt/oip | /opt/oip/speech) continue ;; esac; "
    '[ -e "$d" ] && echo "${d#/}"; done; true'
)


def parse_nac(text: str) -> Nac:
    sec = _sections(text)
    sizes = {}
    for line in sec.get("mtd", []):
        if m := re.match(r"(mtd\d+):\s+([0-9a-fA-F]+)\s", line):
            sizes[m[1]] = int(m[2], 16)
    for line in sec.get("blk", []):
        name, _, sectors = line.partition(" ")
        if sectors.isdigit():
            sizes[name] = int(sectors) * 512
    missing = [name for name in NEEDED if not sizes.get(name)]
    folders = sec.get("folders", [])
    if missing or not folders:
        raise BackupError("This NAC's storage isn't laid out as the emulator expects, missing: "
                          + ", ".join(missing or ["the system's folders"]))
    return Nac(sizes, folders, "".join(sec.get("unit", [])).strip() or "unknown")


def device_pieces(device: str, size: int, name: str | None = None) -> list[Piece]:
    step = PIECE_MIB * MIB
    return [Piece(f"{name or device}.part{i:04d}", f"/dev/{device}", i * PIECE_MIB, min(step, size - i * step))
            for i in range(-(-size // step))]


def make_plan(nac: Nac, extras: bool = False, maps: bool = False) -> list[Piece]:
    plan = [Piece(TAR, "")]
    for device in NEEDED:
        plan += device_pieces(device, nac.sizes[device])
    if extras:
        plan += device_pieces("mmcblk1", HEADER_MIB * MIB, f"mmcblk1-{HEADER_MIB}M")
    for device in (*(EXTRAS if extras else ()), *((MAPS,) if maps else ())):
        plan += device_pieces(device, nac.sizes.get(device, 0))
    return plan


def parse_sums(text: str) -> dict[str, str]:
    return {m[2]: m[1] for line in text.splitlines() if (m := re.match(r"([0-9a-f]{32})  (\S+)$", line))}


def missing_pieces(plan: list[Piece], sums: dict[str, str], sizes: dict[str, int]) -> list[Piece]:
    """The pieces of *plan* that aren't there yet: not in MD5SUMS, or of another size."""
    return [p for p in plan if p.name not in sums or not sizes.get(p.name) or p.size not in (0, sizes[p.name])]


def _need(pieces: list[Piece], tar: int) -> int:
    return sum(p.size or tar for p in pieces)


def _new_name() -> str:
    return f"{PREFIX}{datetime.now():%Y%m%d-%H%M%S}"


class _Meter:
    """Progress lines, with the speed since the start."""

    def __init__(self, todo: list[Piece], status: Log | None) -> None:
        self.total, self.count = _need(todo, TAR_ESTIMATE), len(todo)
        self.done = self.finished = 0
        self._base = 0
        self._status = status
        self._start = self._last = time.monotonic()

    def start_here(self, current: int) -> None:
        """What was copied before now doesn't count for the speed."""
        self._base, self._start = self.done + current, time.monotonic()

    def show(self, current: int, what: str = "") -> None:
        now = time.monotonic()
        if not self._status or now - self._last < 0.5:
            return
        self._last = now
        done = self.done + current
        rate = (done - self._base) / max(now - self._start, 1e-3)
        speed = (f", {rate / 1e6:.1f} MB/s, about {max(self.total - done, 0) / rate / 60:.0f} min left"
                 if rate > 1000 else "")
        self._status(f"File {min(self.finished + 1, self.count)}/{self.count} {what}: {_mb(done)} of about "
                     f"{_mb(max(self.total, done))}{speed}")

    def piece_done(self, piece: Piece, size: int) -> None:
        self.done += size
        self.total += size - (piece.size or TAR_ESTIMATE)
        self.finished += 1


# --- To this PC -------------------------------------------------------------------

def stream_command(pieces: list[Piece], folders: list[str]) -> str:
    """NAC side: the pieces of one device (or system.tar) one after the other, gzipped, on
    stdout; on stderr, after each, "NACDUMP <file> <md5> <records dd read>"."""
    # The name lets backup.CLEANUP find and stop what a lost connection leaves running
    head = "f=/tmp/.nacbk-dump$$; rm -f $f $f.*; mkfifo $f || exit 90; "
    tail = " | nice -n 5 gzip -1; rm -f $f $f.*"
    if not pieces[0].device:
        what = " ".join(shell_quote(d) for d in folders)
        return (head + f"{{ md5sum < $f > $f.md5 & tar -cf - -C / {what} 2>/dev/null | tee $f; wait; "
                f'echo "NACDUMP {TAR} $(cut -c1-32 $f.md5) tar" >&2; }}' + tail)
    body, pos = [f"exec 3< {pieces[0].device}"], 0
    for p in pieces:
        if p.at > pos:  # read and thrown away: no seeking (see above)
            body.append(f"dd bs=1048576 count={p.at - pos} of=/dev/null <&3 2>/dev/null")
        body.append(f"md5sum < $f > $f.md5 & dd bs=1048576 count={p.count} <&3 2>$f.dd | tee $f; wait; "
                    f'echo "NACDUMP {p.name} $(cut -c1-32 $f.md5) $(head -n 1 $f.dd)" >&2')
        pos = p.at + p.count
    return head + "{ " + "; ".join(body) + "; }" + tail


class _Markers:
    """The NAC's stderr, read by a thread."""

    def __init__(self, stream: Any) -> None:
        self.sums: dict[str, str] = {}
        self.other: list[str] = []
        self._changed = threading.Condition()
        self._ended = False
        threading.Thread(target=self._read, args=(stream,), daemon=True).start()

    def _read(self, stream: Any) -> None:
        for raw in stream:
            line = raw.decode(errors="replace").strip()
            with self._changed:
                f = line.split()
                if len(f) >= 3 and f[0] == "NACDUMP":
                    self.sums[f[1]] = f[2]
                elif line:
                    self.other.append(line)
                self._changed.notify_all()
        with self._changed:
            self._ended = True
            self._changed.notify_all()

    def wait_for(self, name: str, timeout: float = 60.0) -> str:
        with self._changed:
            self._changed.wait_for(lambda: name in self.sums or self._ended, timeout)
            return self.sums.get(name, "")

    def reason(self) -> str:
        return f": {'; '.join(self.other[-3:])}" if self.other else ""


def fetch_pieces(ssh: NacSsh, pieces: list[Piece], folders: list[str], folder: Path,
                 on_bytes: Callable[[Piece, int], None], on_piece: Callable[[Piece, int, str], None],
                 cancel: threading.Event) -> None:
    """Copy the pieces of one device; *on_piece(piece, size, md5)* after each verified one."""
    temp = folder / TEMP
    proc = ssh.popen(stream_command(pieces, folders))
    markers = _Markers(proc.stderr)
    over = threading.Event()

    def stop_on_cancel() -> None:  # a read of the stream can block for minutes
        while not over.wait(0.3):
            if cancel.is_set():
                proc.kill()
                return

    threading.Thread(target=stop_on_cancel, daemon=True).start()
    inflate = zlib.decompressobj(wbits=31)
    waiting = list(pieces)
    out, digest, size, tail = open(temp, "wb"), hashlib.md5(), 0, b""

    def finish() -> None:
        nonlocal out, digest, size, tail
        piece = waiting.pop(0)
        out.close()
        there = markers.wait_for(piece.name)
        if cancel.is_set():
            raise BackupCancelled("Dump stopped")
        if there != digest.hexdigest():
            raise BackupError(f"{piece.name}: the copy differs from what the NAC read"
                              if there else f"{piece.name}: the connection was lost{markers.reason()}")
        if not piece.size and (size <= 1024 or tail.strip(b"\0")):  # a whole archive ends with 1024 zeros
            raise BackupError(f"{piece.name}: the NAC did not finish the archive")
        temp.replace(folder / piece.name)
        on_piece(piece, size, digest.hexdigest())
        if waiting:
            out, digest, size, tail = open(temp, "wb"), hashlib.md5(), 0, b""

    try:
        while chunk := proc.stdout.read1(MIB):  # type: ignore[union-attr]
            data = memoryview(inflate.decompress(chunk))
            while data:
                if not waiting:
                    raise BackupError("The NAC sent more than expected")
                piece = waiting[0]
                part = data[:piece.size - size] if piece.size else data
                out.write(part)
                digest.update(part)
                size += len(part)
                tail = (tail + bytes(part[-1024:]))[-1024:]
                data = data[len(part):]
                on_bytes(piece, size)
                if piece.size and size == piece.size:
                    finish()
        if cancel.is_set():
            raise BackupCancelled("Dump stopped")
        if waiting and not waiting[0].size and inflate.eof:
            finish()
        if waiting:
            raise BackupError(f"{waiting[0].name}: the stream ended early ({_mb(size)}){markers.reason()}")
    except zlib.error as e:
        raise BackupError(f"The data from the NAC is damaged: {e}") from e
    finally:
        over.set()
        out.close()
        temp.unlink(missing_ok=True)
        if proc.poll() is None:
            try:
                proc.wait(timeout=5 if not waiting else 0.1)
            except Exception:
                proc.kill()
        proc.wait()
        if waiting:
            try:
                ssh.run_text(CLEANUP)
            except Exception:  # best effort; the next attempt cleans up as well
                pass


def _state(folder: Path) -> str:
    try:
        return (folder / STATE).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def pc_folder(parent: Path, unit: str, resume: bool) -> tuple[Path, bool]:
    """(folder of the dump, whether it continues an unfinished one). *parent* may also
    be the folder of an unfinished dump itself."""
    if resume:
        candidates = [parent, *sorted(parent.glob(PREFIX + "*"), reverse=True)]
        for folder in candidates:
            if _state(folder) == f"unfinished {unit}":
                return folder, True
    return (parent.parent if _state(parent) else parent) / _new_name(), False


def dump_to_pc(ssh: NacSsh, parent: Path | None = None, extras: bool = False, maps: bool = False,
               resume: bool = True, log: Log = lambda _m: None, status: Log | None = None,
               cancel: threading.Event | None = None) -> DumpResult:
    cancel = cancel or threading.Event()
    started = time.monotonic()
    nac = parse_nac(ssh.run_text(CLEANUP + "; " + DISCOVER))
    folder, continued = pc_folder(parent or DEFAULT_BACKUP_DIR, nac.unit, resume)
    folder.mkdir(parents=True, exist_ok=True)
    sums_file = folder / SUMS
    sums = parse_sums(sums_file.read_text(encoding="utf-8")) if sums_file.exists() else {}
    plan = make_plan(nac, extras, maps)
    todo = missing_pieces(plan, sums, {f.name: f.stat().st_size for f in folder.iterdir() if f.is_file()})
    log(f"{'Continuing the unfinished dump' if continued else 'New dump'} in {folder}: "
        f"{len(todo)} of {len(plan)} files to copy, about {_mb(_need(todo, TAR_ESTIMATE))}")
    need, free = _need(todo, TAR_RESERVE), shutil.disk_usage(folder).free
    if need > free:
        if not continued:
            folder.rmdir()
        raise BackupError(f"Not enough disk space in {folder.parent}: {_mb(need)} needed, {_mb(free)} free")
    (folder / STATE).write_text(f"unfinished {nac.unit}\n", encoding="utf-8", newline="\n")
    (folder / "report.txt").write_text(ssh.run_text(_INFO), encoding="utf-8", newline="\n")
    meter = _Meter(todo, status)

    def on_piece(piece: Piece, size: int, md5: str) -> None:
        sums[piece.name] = md5
        sums_file.write_text("".join(f"{s}  {n}\n" for n, s in sums.items()), encoding="utf-8", newline="\n")
        meter.piece_done(piece, size)
        todo.remove(piece)
        log(f"   {piece.name}  {_mb(size)}, verified")

    failures = 0
    while todo:
        if cancel.is_set():
            raise BackupCancelled("Dump stopped")
        before = len(todo)
        try:
            fetch_pieces(ssh, [p for p in todo if p.device == todo[0].device], nac.folders, folder,
                         lambda p, n: meter.show(n, p.name), on_piece, cancel)
            failures = 0
        except BackupCancelled:
            raise
        except SshError as e:
            failures = 1 if len(todo) < before else failures + 1
            if failures >= RETRIES:
                raise
            log(f"   {e}. Trying again in {RETRY_SECONDS:.0f} s…")
            cancel.wait(RETRY_SECONDS)
    (folder / STATE).write_text(f"complete {nac.unit}\n", encoding="utf-8", newline="\n")
    return DumpResult(folder, len(plan), time.monotonic() - started)


# --- To a USB drive on the NAC ------------------------------------------------------

# Arguments: the drive's mount point, the dump's folder, 1 = mount read-only at the end,
# the eMMC's ID, then the folders for system.tar. Reads $JOB/plan, writes $JOB/status.
JOB_SCRIPT = r"""#!/bin/sh
J=/tmp/.nacdump M=$1 OUT=$2 RO=$3 UNIT=$4
shift 4
say() { echo "$*" >> $J/status; }
end() {
    trap '' TERM
    rm -f piece.tmp
    cp $J/status log.txt
    cd /
    sync
    [ "$RO" != 1 ] || mount -o remount,ro "$M" || say "LOG The drive is still read-write: wait 10 s before removing it"
    say "$*"
    exit
}
size() { ls -ln "$1" 2>/dev/null | awk '{print $5}'; }
forget() { grep -v "  $1\$" MD5SUMS > MD5SUMS.new; mv MD5SUMS.new MD5SUMS; }

cd "$OUT" || { cd /; end "FAILED The folder on the drive can't be opened"; }
trap 'end STOPPED' TERM
opened=
while read -r name dev at count bytes <&4; do
    say "START $name"
    if [ "$dev" = - ]; then
        sum=$(nice -n 19 tar -cf - -C / "$@" 2>/dev/null | tee piece.tmp | md5sum)
        # A finished archive ends with 1024 zero bytes
        [ "$(size piece.tmp)" -gt 1024 ] && [ "$(tail -c 1024 piece.tmp | tr -d '\000' | wc -c)" -eq 0 ] ||
            end "FAILED $name could not be written whole (drive full or removed?)"
    else
        [ -r "$dev" ] || end "FAILED $dev can't be read"    # a failed exec would end the script here
        [ "$opened" = "$dev" ] || { exec 3< "$dev"; opened=$dev pos=0; }
        ahead=$((at - pos))
        if [ $ahead -gt 0 ]; then    # read and thrown away: this dd can't seek beyond 4 GiB
            nice -n 19 dd bs=1048576 count=$ahead of=/dev/null <&3 2>$J/dd
            grep -q "^$ahead+0 records in" $J/dd || end "FAILED $dev could not be read up to $name"
        fi
        sum=$(nice -n 19 dd bs=1048576 count=$count <&3 2>/dev/null | tee piece.tmp | md5sum)
        pos=$((at + count))
        [ "$(size piece.tmp)" = "$bytes" ] || end "FAILED $name could not be written whole (drive full or removed?)"
    fi
    sync
    mv piece.tmp "$name" && forget "$name" && echo "${sum%% *}  $name" >> MD5SUMS || end "FAILED $name could not be saved"
    say "PIECE $name $(size "$name")"
done 4< $J/plan
exec 3<&-

# Read back from the drive, not from the memory
sync
echo 3 > /proc/sys/vm/drop_caches
n=$(grep -c . MD5SUMS) i=0 bad=
while read -r sum name <&4; do
    i=$((i + 1))
    say "CHECK $i $n $name"
    [ "$(nice -n 19 md5sum < "$name" | cut -c1-32)" = "$sum" ] || bad="$bad $name"
done 4< MD5SUMS
if [ -n "$bad" ]; then
    for name in $bad; do forget "$name"; done
    end "FAILED Read back differently from the drive:$bad. Run the dump again to copy only these"
fi
echo "complete $UNIT" > dump-state.txt || end "FAILED The drive can't be written"
end "DONE $n"
"""

_ALIVE = f'p=$(cat {JOB}/pid 2>/dev/null) && [ -n "$p" ] && grep -q nacdump /proc/$p/cmdline 2>/dev/null'


class _RunnerText:
    """The manager's command runner with NacSsh's run_text()."""

    def __init__(self, runner: Any) -> None:
        self._runner = runner

    def run_text(self, command: str) -> str:
        return self._runner.run(command, timeout=10.0).stdout


def load_destinations(runner: Any) -> tuple[dict[str, list[tuple[str, str]]], str]:
    """The USB drives on the NAC as (mount point, label) for the field "dest", and a note for the form."""
    source = _RunnerText(runner)
    drives = list({d.device: d for d in find_usb_drives(source)}.values())  # type: ignore[arg-type]
    models = {}
    if drives:
        for line in source.run_text('for d in /sys/block/sd*; do echo "${d##*/} $(cat $d/device/vendor) '
                                    '$(cat $d/device/model)"; done').splitlines():
            disk, _, model = line.partition(" ")
            models[disk] = " ".join(model.split())
    options = []
    for d in drives:
        model = models.get(re.sub(r"\d+$", "", d.device.rsplit("/", 1)[1]), "")
        parts = [f"USB drive {PurePosixPath(d.mount).name}", model, d.fstype, f"{_mb(d.free)} free"]
        options.append((d.mount, ", ".join(p for p in parts if p)))
    if not options:
        return {}, "No USB drive on the NAC: plug one in, wait a few seconds, then Refresh."
    return {"dest": options}, f"{len(options)} USB drive{'s' if len(options) > 1 else ''} on the NAC."


def _usb_folder(ssh: NacSsh, drive: UsbDrive, unit: str, resume: bool) -> tuple[str, bool]:
    if resume:
        states = ssh.run_text(f"cd {shell_quote(drive.mount)} && grep -H . {PREFIX}*/{STATE} 2>/dev/null; true")
        for line in sorted(states.splitlines(), reverse=True):
            path, _, state = line.partition(":")
            if state.strip() == f"unfinished {unit}":
                return str(PurePosixPath(drive.mount) / PurePosixPath(path).parent), True
    return str(PurePosixPath(drive.mount) / _new_name()), False


def _start_job(ssh: NacSsh, mount: str | None, extras: bool, maps: bool, resume: bool, log: Log) -> None:
    nac = parse_nac(ssh.run_text(DISCOVER))
    drive = pick_drive(find_usb_drives(ssh), mount)
    folder, continued = _usb_folder(ssh, drive, nac.unit, resume)
    q, qm = shell_quote(folder), shell_quote(drive.mount)
    sums = parse_sums(ssh.run_text(f"cat {q}/{SUMS} 2>/dev/null; true"))
    plan = make_plan(nac, extras, maps)
    todo = missing_pieces(plan, sums, _file_sizes(ssh, folder))
    log(f"{'Continuing the unfinished dump' if continued else 'New dump'} in {folder}: "
        f"{len(todo)} of {len(plan)} files to copy, about {_mb(_need(todo, TAR_ESTIMATE))}")
    need = _need(todo, TAR_RESERVE)
    if need > drive.free:
        raise BackupError(f"Not enough space on the USB drive: {_mb(need)} needed, {_mb(drive.free)} free")
    try:
        if drive.read_only:
            log(f"Mounting {drive.mount} read-write until the dump ends")
            ssh.run_text(f"mount -o remount,rw {qm}")
        ssh.run_text(f"mkdir -p {q} && cd {q} && echo 'unfinished {nac.unit}' > {STATE} && touch {SUMS} && "
                     f"{{ {_INFO}; }} > report.txt")
        lines = "".join(f"{p.name} {p.device or '-'} {p.at} {p.count} {p.size}\n" for p in todo)
        ssh.run_text(f"rm -rf {JOB}; mkdir {JOB} && cat > {JOB}/plan", lines.encode())
        ssh.run_text(f"cat > {JOB}/job.sh", JOB_SCRIPT.encode())
        args = " ".join([qm, q, str(int(drive.read_only)), nac.unit, *map(shell_quote, nac.folders)])
        ssh.run_text(f"echo {q} > {JOB}/folder; : > {JOB}/status; "
                     f"setsid sh {JOB}/job.sh {args} > {JOB}/output 2>&1 < /dev/null & echo $! > {JOB}/pid")
    except SshError as e:
        if drive.read_only:
            try:
                ssh.run_text(f"{_ALIVE} || mount -o remount,ro {qm}")
            except SshError:
                pass
        raise BackupError(f"Could not start the dump on {drive.mount}: {e}") from e


def _follow_job(ssh: NacSsh, folder: str, log: Log, status: Log | None, cancel: threading.Event) -> int:
    """Until the job on the NAC ends; returns the number of files in the dump."""
    todo = {}
    for line in ssh.run_text(f"cat {JOB}/plan").splitlines():
        name, device, at, _, size = line.split()
        todo[name] = Piece(name, device, int(at), int(size))
    meter = _Meter(list(todo.values()), status)
    temp = shell_quote(f"{folder}/{TEMP}")
    seen, current, stopping, first = 0, "", False, True
    answered = time.monotonic()
    while True:
        if cancel.is_set() and not stopping:
            try:
                ssh.run_text(f"{_ALIVE} && kill -TERM -$p; true")
                stopping = True
            except SshError:
                pass
        time.sleep(POLL_SECONDS)
        try:  # alive is looked at before the status: a job that just ended has its last line there
            out = ssh.run_text(f"{_ALIVE} && a=1 || a=0; sed -n '{seen + 1},$p' {JOB}/status 2>/dev/null; "
                               f"echo \"@@ $a $(ls -ln {temp} 2>/dev/null | awk '{{print $5}}')\"")
        except SshError as e:
            if time.monotonic() - answered > LOST_SECONDS:
                raise BackupError("The NAC doesn't answer any more. The dump goes on there if the NAC is on: "
                                  "run it again to follow or continue it") from e
            if status:
                status("The NAC doesn't answer; the dump goes on there. Trying again…")
            continue
        answered = time.monotonic()
        lines, _, tail = out.rpartition("@@ ")
        alive, _, written = tail.strip().partition(" ")
        for line in lines.splitlines():
            if not line.strip():
                continue
            seen += 1
            word, _, rest = line.partition(" ")
            if word == "START":
                current = rest
            elif word == "PIECE":
                name, _, size = rest.partition(" ")
                meter.piece_done(todo[name], int(size))
                log(f"   {name}  {_mb(int(size))}")
            elif word == "CHECK":
                current = ""
                if status:
                    i, n, name = rest.split()
                    status(f"Reading back from the drive to verify: {i}/{n} {name}")
            elif word == "LOG":
                log(rest)
            elif word == "FAILED":
                raise BackupError(rest)
            elif word == "STOPPED":
                raise BackupCancelled("Dump stopped")
            elif word == "DONE":
                return int(rest)
        if alive == "0":
            if stopping:
                raise BackupCancelled("Dump stopped")
            raise BackupError("The dump on the NAC ended without a result (NAC restarted?). Run it again to continue")
        size_now = int(written) if written.isdigit() else 0
        if first:  # a job followed from the middle
            meter.start_here(size_now)
            first = False
        if current and not stopping:
            meter.show(size_now, current)


def dump_to_usb(ssh: NacSsh, mount: str | None = None, extras: bool = False, maps: bool = False,
                resume: bool = True, log: Log = lambda _m: None, status: Log | None = None,
                cancel: threading.Event | None = None) -> DumpResult:
    """*mount*: the drive (None: the one with the most free space)."""
    started = time.monotonic()
    running = ssh.run_text(f"{_ALIVE} && cat {JOB}/folder; true").strip()
    if not running:
        _start_job(ssh, mount, extras, maps, resume, log)
        running = ssh.run_text(f"cat {JOB}/folder").strip()
    elif mount and str(PurePosixPath(running).parent) != mount:
        raise BackupError(f"A dump to {running} is still running on the NAC: choose that drive to follow it")
    else:
        log(f"A dump to {running} is already running on the NAC: following it")
    files = _follow_job(ssh, running, log, status, cancel or threading.Event())
    return DumpResult(PurePosixPath(running), files, time.monotonic() - started)


# --- CLI ------------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Dump the NAC for the PSA NAC Emulator, over SSH.")
    ap.add_argument("--host", default=DEFAULT_HOST)
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--list", action="store_true", help="show the files to copy and the USB drives, and exit")
    ap.add_argument("--usb", nargs="?", const="", metavar="MOUNT", help="write to a USB drive on the NAC")
    ap.add_argument("--out", help="folder on this PC that gets the dump's folder (default: backups/)")
    ap.add_argument("--extras", action="store_true", help="also copy what the emulator doesn't read")
    ap.add_argument("--maps", action="store_true", help="also copy the maps partition")
    ap.add_argument("--new", action="store_true", help="don't continue an unfinished dump")
    args = ap.parse_args(argv)
    ssh = NacSsh(args.host, args.port)
    show = {"log": lambda m: print("\r" + m.ljust(110), file=sys.stderr, flush=True),
            "status": lambda m: print("\r" + m.ljust(110), end="", file=sys.stderr, flush=True)}
    what = {"extras": args.extras, "maps": args.maps, "resume": not args.new}
    try:
        if args.list:
            for p in make_plan(parse_nac(ssh.run_text(DISCOVER)), args.extras, args.maps):
                print(f"{p.name:<28}{_mb(p.size) if p.size else '?':>10}")
            for d in find_usb_drives(ssh):
                print(f"USB drive: {d.mount} ({d.device}, {d.fstype}, {_mb(d.free)} free)")
            return 0
        if args.usb is not None:
            result = dump_to_usb(ssh, args.usb or None, **what, **show)
        else:
            result = dump_to_pc(ssh, Path(args.out) if args.out else None, **what, **show)
        print(f"\nDump in {result.folder}: {result.files} files, {result.seconds / 60:.1f} min")
        return 0
    except KeyboardInterrupt:
        print("\nStopped following; run it again to continue.", file=sys.stderr)
        return 130
    except (SshError, OSError) as e:
        print(f"\nerror: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
