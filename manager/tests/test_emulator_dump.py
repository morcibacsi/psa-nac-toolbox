"""Dump for the PSA NAC Emulator: the scripts run for real in a local POSIX shell,
against files standing in for the NAC's devices and the USB drive."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import threading

import pytest

from nac_manager import emulator_dump as ed
from nac_manager.backup import CLEANUP, BackupCancelled, BackupError
from nac_manager.config import AppConfig
from nac_manager.tasks import get_task
from tests.conftest import settle

SH = shutil.which("sh")
TOOLS = all(shutil.which(t) for t in ("mkfifo", "tee", "md5sum", "awk", "ls", "tar", "dd", "sed", "gzip"))
MiB = 1024 * 1024
UNIT = "150100424753"
# As the emulator's setup.sh requires them
EMULATOR_FILES = ["system.tar", "mtd0.part0000", "mmcblk1p1.part0000", "mmcblk1p2.part0000", "mmcblk1p2.part0001",
                  "mmcblk1p2.part0002", "mmcblk1p3.part0000"]


def _discovery(sizes: dict[str, int]) -> str:
    mtd = "".join(f'{n}: {s:08x} 00040000 "x"\n' for n, s in sizes.items() if n.startswith("mtd"))
    blk = "".join(f"{n} {s // 512}\n" for n, s in sizes.items() if n.startswith("mmc"))
    return f"@@mtd\ndev:    size   erasesize  name\n{mtd}@@blk\n{blk}@@unit\n{UNIT}\n@@folders\netc\nopt/ui\n"


def test_plan_has_the_emulators_names_and_cuts():
    p2, p4 = 3868672 * 1024, 25206784 * 1024  # of a real NAC
    nac = ed.parse_nac(_discovery({"mtd0": 0x1800000, "mtd1": 0x800000, "mtd2": 0x3e000000, "mmcblk1": 1 << 34,
                                   "mmcblk1boot0": 16 * MiB, "mmcblk1boot1": 16 * MiB, "mmcblk1p1": 128 * MiB,
                                   "mmcblk1p2": p2, "mmcblk1p3": 1172 * MiB, "mmcblk1p4": p4}))
    assert nac.unit == UNIT and nac.folders == ["etc", "opt/ui"]
    plan = {p.name: p for p in ed.make_plan(nac)}
    assert list(plan)[:4] == ["system.tar", "mtd0.part0000", "mmcblk1p1.part0000", "mmcblk1p2.part0000"]
    assert sum(p.size for p in plan.values() if p.device == "/dev/mmcblk1p2") == p2
    last = plan["mmcblk1p2.part0014"]
    assert (last.at, last.count) == (14 * 256, 194) and "mmcblk1p2.part0015" not in plan
    assert not any("mtd2" in n or "p4" in n or "16M" in n for n in plan)
    everything = {p.name: p for p in ed.make_plan(nac, extras=True, maps=True)}
    assert everything["mmcblk1-16M.part0000"].size == 16 * MiB
    assert {"mmcblk1boot0.part0000", "mtd2.part0003", "mmcblk1p4.part0096"} <= set(everything)


def test_a_nac_with_other_partitions_is_refused():
    with pytest.raises(BackupError, match="missing: mmcblk1p1, mmcblk1p2, mmcblk1p3"):
        ed.parse_nac(_discovery({"mtd0": MiB}))


def test_devices_are_never_read_with_skip():
    """The NAC's dd copies other data with skip= beyond 4 GiB, without an error."""
    pieces = ed.device_pieces("mmcblk1p4", 5 * 1024 * MiB)[18:]
    command = ed.stream_command(pieces, [])
    assert "skip=" not in command + ed.job_script().decode()
    assert "count=4608 of=/dev/null <&3" in command


class FakeNac:
    """Runs commands in a local shell with the NAC's paths mapped into tmp."""

    target = "root@fake"

    def __init__(self, tmp) -> None:
        self.root, self.work, self.usb = tmp / "root", tmp / "work", tmp / "usb"
        for d in (self.root / "dev", self.root / "etc", self.root / "opt/ui", self.work, self.usb):
            d.mkdir(parents=True)
        (self.root / "etc/os-release").write_text("NAC\n")
        (self.root / "opt/ui/page.qml").write_text("Item {}\n")
        self.sizes = {"mtd0": MiB, "mmcblk1p1": MiB, "mmcblk1p2": 5 * MiB, "mmcblk1p3": MiB + 512}
        self.data = {}
        for name, size in self.sizes.items():
            self.data[name] = os.urandom(size)
            (self.root / "dev" / name).write_bytes(self.data[name])
        self.read_only = True
        self.free_kb = 9_000_000
        self.streams: list[str] = []
        self.cut_after: int | None = None  # bytes of the next stream, then the connection is lost
        self.damage = ""

    def _map(self, cmd: str) -> str:
        root, work = self.root.as_posix(), self.work.as_posix()
        for name in self.sizes:
            cmd = cmd.replace(f"/dev/{name}", f"{root}/dev/{name}")
        return (cmd.replace("-C / ", f"-C {root} ").replace("/tmp/.nac", f"{work}/nac")
                .replace("/tmp/nac-usbdrive.lock", f"{work}/lock")
                .replace('ln -s "pid-$$" "$L"', 'echo "pid-$$" > "$L"').replace("readlink", "cat")  # no links here
                .replace("/proc/sys/vm/drop_caches", "/dev/null").replace("setsid ", "")
                .replace('grep -q nacdump /proc/$p/cmdline 2>/dev/null', 'kill -0 $p 2>/dev/null')
                .replace('! mount -o remount,ro "$M"', f"! touch {work}/ro")
                .replace("mount -o remount,ro", f"touch {work}/ro; :").replace("mount -o remount,rw", ":").replace("kill -TERM -$p", "kill -TERM $p"))

    def run_text(self, command: str, input: bytes | None = None) -> str:
        if (self.work / "ro").exists():
            (self.work / "ro").unlink()
            self.read_only = True
        if command == "cat /proc/mounts":
            return f"/dev/sda1 {self.usb.as_posix()} vfat {'ro' if self.read_only else 'rw'},relatime 0 0\n"
        if command.startswith("df -k"):
            return f"Filesystem 1K-blocks Used Available Use% Mounted on\n/dev/sda1 1 1 {self.free_kb} 1% /x\n"
        if "@@folders" in command:
            return _discovery(self.sizes)
        if command == CLEANUP:
            return ""
        if "mount -o remount,rw" in command:
            self.read_only = False
            return ""
        assert not (command.startswith("mkdir -p") and self.read_only), "the drive isn't writable yet"
        command = re.sub(r"\{ echo '## os-release'.*?; \} > report", "echo info > report", command)
        if command.startswith("echo '## os-release'"):
            return "info\n"
        if input and "job.sh" in command:
            input = self._map(input.decode()).replace("sync\necho 3", f"{self.damage}\nsync\necho 3").encode()
        if input and command.endswith("/plan"):
            input = self._map(input.decode()).encode()
        # Output to files: a background job would keep a pipe open
        out = self.work / "out"
        with open(out, "wb") as f:
            subprocess.run([SH, "-c", self._map(command)], input=input or b"", stdout=f, stderr=f, timeout=60)
        return out.read_text(encoding="utf-8", errors="replace")

    def popen(self, command: str):
        self.streams.append(command)
        cmd = self._map(command)
        if self.cut_after is not None:
            cmd = f"{{ {cmd}; }} | head -c {self.cut_after}"
            self.cut_after = None
        return subprocess.Popen([SH, "-c", cmd], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE)


@pytest.fixture
def nac(tmp_path, monkeypatch):
    if not SH or not TOOLS:
        pytest.skip("no POSIX tools")
    monkeypatch.setattr(ed, "PIECE_MIB", 2)
    monkeypatch.setattr(ed, "POLL_SECONDS", 0.2)
    monkeypatch.setattr(ed, "RETRY_SECONDS", 0.01)
    monkeypatch.setattr(ed, "TAR_RESERVE", MiB)
    return FakeNac(tmp_path)


def _check(folder, nac) -> None:
    """What the emulator's setup.sh checks and reads."""
    sums = ed.parse_sums((folder / "MD5SUMS").read_text())
    assert sorted(sums) == sorted(EMULATOR_FILES)
    assert b"\r" not in (folder / "MD5SUMS").read_bytes()
    for name, md5 in sums.items():
        assert hashlib.md5((folder / name).read_bytes()).hexdigest() == md5, name
    for device, data in nac.data.items():
        assert b"".join(p.read_bytes() for p in sorted(folder.glob(f"{device}.part*"))) == data, device
    names = subprocess.run(["tar", "-tf", "system.tar"], cwd=folder, capture_output=True, text=True).stdout.split()
    assert {"etc/os-release", "opt/ui/page.qml"} <= set(names)
    assert (folder / "dump-state.txt").read_text().strip() == f"complete {UNIT}"
    assert (folder / "report.txt").exists() and not (folder / ed.TEMP).exists()


def test_dump_to_pc(nac, tmp_path):
    result = ed.dump_to_pc(nac, tmp_path / "pc")
    assert result.files == len(EMULATOR_FILES) and result.folder.parent == tmp_path / "pc"
    _check(result.folder, nac)
    # A complete dump is not continued: the next one is new
    assert ed.pc_folder(tmp_path / "pc", UNIT, True)[1] is False


def test_dump_to_pc_goes_on_after_a_lost_connection(nac, tmp_path):
    real, logs = nac.popen, []

    def popen(command):
        if "mmcblk1p2" in command and not any("mmcblk1p2" in s for s in nac.streams):
            nac.cut_after = 3 * MiB  # random data doesn't shrink: within the second piece
        return real(command)

    nac.popen = popen
    result = ed.dump_to_pc(nac, tmp_path / "pc", log=logs.append)
    _check(result.folder, nac)
    assert any("Trying again" in line for line in logs)
    again = [s for s in nac.streams if "mmcblk1p2" in s][1]
    assert "mmcblk1p2.part0000" not in again and "count=2 of=/dev/null" in again  # only what was missing


def test_dump_to_pc_stops_and_continues_the_same_nac_only(nac, tmp_path):
    cancel, seen = threading.Event(), []

    def log(line):
        seen.append(line)
        if "mmcblk1p1.part0000" in line:
            cancel.set()

    with pytest.raises(BackupCancelled):
        ed.dump_to_pc(nac, tmp_path / "pc", log=log, cancel=cancel)
    folder, = (tmp_path / "pc").iterdir()
    assert (folder / "dump-state.txt").read_text().strip() == f"unfinished {UNIT}"
    assert ed.pc_folder(tmp_path / "pc", "another", True)[1] is False
    assert ed.pc_folder(tmp_path / "pc", UNIT, False)[1] is False
    assert ed.pc_folder(folder, UNIT, True) == (folder, True)  # the dump's own folder was chosen
    nac.streams.clear()
    assert ed.dump_to_pc(nac, tmp_path / "pc").folder == folder
    assert not any("mmcblk1p1" in s for s in nac.streams)
    _check(folder, nac)


def test_dump_to_usb(nac):
    logs = []
    result = ed.dump_to_usb(nac, nac.usb.as_posix(), log=logs.append)
    folder, = nac.usb.iterdir()
    assert folder.name == result.folder.name and result.files == len(EMULATOR_FILES)
    _check(folder, nac)
    nac.run_text("true")
    assert nac.read_only  # mounted read-only again


def test_dump_to_usb_copies_again_what_reads_back_differently(nac):
    nac.damage = "printf X >> mmcblk1p1.part0000"
    with pytest.raises(BackupError, match="Read back differently from the drive: mmcblk1p1.part0000"):
        ed.dump_to_usb(nac)
    nac.run_text("true")
    assert nac.read_only
    nac.damage, logs = "", []
    ed.dump_to_usb(nac, log=logs.append)
    assert "Continuing" in logs[0] and "1 of 7 files" in logs[0]
    folder, = nac.usb.iterdir()
    _check(folder, nac)


def test_dump_to_usb_needs_the_space(nac):
    nac.free_kb = 100
    with pytest.raises(BackupError, match="Not enough space"):
        ed.dump_to_usb(nac)
    assert nac.read_only and not list(nac.usb.iterdir())


class _Runner:
    """The manager's runner on a NAC with the given USB drives: {device: mount point}."""

    channel = "ssh"
    uart = None
    ssh_target = ""

    def __init__(self, drives: dict[str, str]) -> None:
        self.drives = drives

    def close(self) -> None:
        pass

    def run(self, command, timeout=10.0):
        from nac_manager.models import CommandResult

        out = ""
        if command == "cat /proc/mounts":
            out = "".join(f"/dev/{d} {m} vfat ro 0 0\n" for d, m in self.drives.items())
        elif command.startswith("df -k"):
            out = "Filesystem\n/dev/x 64000000 1 32000000 1% /x\n"
        elif "device/model" in command:
            out = "sda Kingston DataTraveler\nsdb SanDisk Ultra\n"
        return CommandResult(command=command, exit_code=0, stdout=out)


async def test_task_offers_this_pc_and_every_drive(tmp_path):
    from nac_manager.tui.app import NACManagerApp
    from textual.widgets import Button, Select, Static

    cfg = AppConfig()
    cfg.journal.path = str(tmp_path / "j.db")
    app = NACManagerApp(cfg)
    async with app.run_test(size=(160, 50)) as pilot:
        tasks = app.query_one("TasksScreen")
        source = app.query_one("#task-values-source", Static)
        await tasks._show_task(get_task("emulator_dump"))
        await pilot.pause()

        def dest() -> Select:
            return app.query_one(f"#tp-{tasks._form_gen}-dest", Select)

        def offered() -> list[str]:
            return [value for _, value in dest()._options]

        assert "Not connected" in str(source.render())
        assert dest().value == "pc" and offered() == ["pc"]

        runner = app.manager._runner = _Runner({"sda1": "/media/ONE", "sdb1": "/media/TWO"})
        refresh = app.query_one(f"#refresh-tp-{tasks._form_gen}-dest", Button)
        refresh.press()
        await settle(pilot, lambda: "2 USB drives" in str(source.render()))
        assert offered() == ["pc", "/media/ONE", "/media/TWO"]
        assert dest()._options[2][0] == "USB drive TWO, SanDisk Ultra, vfat, 32.77 GB free"
        dest().value = "/media/TWO"
        await settle(pilot, lambda: tasks._raw["emulator_dump"]["dest"] == "/media/TWO")

        # Kept when the drives are read again, and when the task is opened again
        refresh.press()
        await pilot.pause(0.3)
        assert dest().value == tasks._raw["emulator_dump"]["dest"] == "/media/TWO"
        await tasks._show_task(get_task("ping"))
        await tasks._show_task(get_task("emulator_dump"))
        await settle(pilot, lambda: "2 USB drives" in str(source.render()))
        assert dest().value == "/media/TWO"

        # Unplugged: back to this PC
        runner.drives = {"sda1": "/media/ONE"}
        app.query_one(f"#refresh-tp-{tasks._form_gen}-dest", Button).press()
        await settle(pilot, lambda: "1 USB drive on" in str(source.render()))
        await pilot.pause(0.2)
        assert dest().value == tasks._raw["emulator_dump"]["dest"] == "pc"


async def test_task_links_to_the_emulator(tmp_path, monkeypatch):
    from nac_manager.tui.app import NACManagerApp
    from textual.widgets import Link

    cfg = AppConfig()
    cfg.journal.path = str(tmp_path / "j.db")
    app = NACManagerApp(cfg)
    opened = []
    monkeypatch.setattr(app, "open_url", lambda url, **_: opened.append(url))
    async with app.run_test(size=(120, 40)) as pilot:
        tasks = app.query_one("TasksScreen")
        app.query_one("TabbedContent").active = app.query_one("TasksScreen").parent.id
        await pilot.pause()
        await tasks._show_task(get_task("emulator_dump"))
        await pilot.pause()
        link = app.query_one("#task-link", Link)
        assert str(link.render()) == "https://github.com/DrumSlayers/psa-nac-emulator"
        await pilot.click("#task-link")
        assert opened == ["https://github.com/DrumSlayers/psa-nac-emulator"]
        await tasks._show_task(get_task("ping"))
        assert not link.display
        await tasks._show_task(get_task("emulator_dump"))
        assert link.display
        await tasks._show_overview("texts")
        assert not link.display


def _start_on_the_nac(nac, **changes: str):
    """The dump as the NAC settings page starts it: nacdump.sh, which goes on as nacdump-job.sh."""
    share = nac.work / "appserver"
    job = nac.work / "nacdump"
    shutil.rmtree(job, ignore_errors=True)
    for folder in (share, job):
        folder.mkdir(exist_ok=True)
    sysfs = nac.root / "sys"
    for name, size in nac.sizes.items():
        (sysfs / name).mkdir(parents=True, exist_ok=True)
        (sysfs / name / "size").write_text(f"{size // 512}\n")
    (sysfs / "mmcblk1/device").mkdir(parents=True, exist_ok=True)
    (sysfs / "mmcblk1/device/cid").write_text(UNIT + "\n")
    (nac.root / "mtd").write_text(f'dev:    size   erasesize  name\nmtd0: {nac.sizes["mtd0"]:08x} 00040000 "x"\n')
    (nac.root / "mounts").write_text(f"/dev/sda1 {nac.usb.as_posix()} vfat ro,relatime 0 0\n")
    for name in ("nacdump.sh", "nacdump-job.sh"):
        text = ed.read(f"/Data/mnt-wt/custom/share/appserver/{name}").decode()
        for old, new in {"PIECE=256": "PIECE=2", "TAR=1200": "TAR=1", "/sys/class/block": sysfs.as_posix(),
                         "/proc/mtd": f"{nac.root.as_posix()}/mtd", "/proc/mounts": f"{nac.root.as_posix()}/mounts",
                         "/proc/cmdline": "/dev/null", "/proc/partitions": "/dev/null",
                         " /dev/$1 ": f" {nac.root.as_posix()}/dev/$1 ",
                         "for d in /bin /boot /etc": f"cd {nac.root.as_posix()}; for d in /etc", **changes}.items():
            text = text.replace(old, new)
        text = re.sub(r'for d in /etc .*?; do', 'for d in /etc /opt/ui; do', text)
        text = text.replace('[ ! -e "$d" ] ||', '[ ! -e ".$d" ] ||')
        (share / name).write_bytes(nac._map(text).encode())
    subprocess.run([SH, f"{share.as_posix()}/nacdump.sh", nac.usb.as_posix()], stdin=subprocess.DEVNULL,
                   stdout=open(nac.work / "out", "wb"), stderr=subprocess.STDOUT, timeout=60)
    return (job / "status").read_text().splitlines()


def test_dump_started_on_the_nac(nac):
    lines = _start_on_the_nac(nac)
    assert lines[-1] == f"DONE {len(EMULATOR_FILES)}", (nac.work / "out").read_text()
    folder, = nac.usb.iterdir()
    _check(folder, nac)
    assert (nac.work / "ro").exists() and not (nac.work / "lock").exists()
    # The plan is the manager's
    planned = [line.split() for line in (nac.work / "nacdump/plan").read_text().splitlines()]
    expected = ed.make_plan(ed.parse_nac(_discovery(nac.sizes)))
    assert [(p[0], int(p[2]), int(p[3]), int(p[4])) for p in planned] == [(p.name, p.at, p.count, p.size) for p in expected]


def test_a_dump_started_on_the_nac_continues_the_managers(nac):
    nac.damage = "printf X >> mmcblk1p1.part0000"
    with pytest.raises(BackupError, match="Read back differently"):
        ed.dump_to_usb(nac)
    folder, = nac.usb.iterdir()
    (folder / "piece.tmp").write_bytes(b"left by a power cut")
    other = nac.usb / "nac-dump-20990101-000000"  # of another NAC: left alone
    other.mkdir()
    (other / "dump-state.txt").write_text("unfinished another\n")
    lines = _start_on_the_nac(nac)
    assert [line for line in lines if line.startswith("PIECE")] == [f"PIECE mmcblk1p1.part0000 {MiB}"]
    assert lines[-1] == f"DONE {len(EMULATOR_FILES)}"
    _check(folder, nac)
    assert [p.name for p in other.iterdir()] == ["dump-state.txt"]


def test_a_dump_on_the_nac_that_cannot_start_says_why(nac):
    full = _start_on_the_nac(nac, **{"TAR=1 ": "TAR=900000000 "})
    assert re.fullmatch(r"FAILED Not enough space: \d+ MB needed, \d+ MB free", full[-1])
    nac.sizes["mmcblk1p3"] = 0
    assert _start_on_the_nac(nac) == ["FAILED This NAC's storage isn't laid out as the emulator expects"]
    assert not list(nac.usb.iterdir()) and not (nac.work / "lock").exists()


def test_action_sends_the_choice_to_the_right_place(monkeypatch, tmp_path):
    from nac_manager.actions import emulator_dump as action
    from nac_manager.models import ActionStatus, JournalEntry

    calls = []
    result = ed.DumpResult(tmp_path, 7, 60.0)
    monkeypatch.setattr(action, "dump_to_pc", lambda ssh, *a, **k: calls.append(("pc", *a)) or result)
    monkeypatch.setattr(action, "dump_to_usb", lambda ssh, *a, **k: calls.append(("usb", *a)) or result)
    act = action.EmulatorDump(None)  # type: ignore[arg-type]
    for values in ({"dest": "pc"}, {"dest": "pc", "pc_folder": str(tmp_path)}, {"dest": "/media/TWO"}):
        entry = act.apply(JournalEntry(), nac_ip="192.0.2.1", **values)
        assert entry.status == ActionStatus.VERIFIED and entry.after_state["files"] == 7
    assert calls == [("pc", None), ("pc", tmp_path), ("usb", "/media/TWO")]
