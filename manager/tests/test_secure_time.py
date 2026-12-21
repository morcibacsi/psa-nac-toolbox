"""Dashboard and task readers, installed on the NAC or copied to /tmp."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import nac_manager.app  # noqa: F401  (registers actions)
from nac_manager import remote_files, secure_time
from nac_manager.config import AppConfig
from nac_manager.models import DeviceInfo

NOW = "SECURETIME_NOW=1668413520\nSECURETIME_NOW_ISO=2022-11-14 08:12:00Z\n"


class FakeRunner:
    """Answers each command with the next output."""

    def __init__(self, *outputs: str, ssh: bool = True) -> None:
        self.outputs = list(outputs)
        self.ssh = ssh
        self.uploads: list[tuple[str, bytes]] = []

    def run(self, command: str, timeout: float = 0) -> SimpleNamespace:
        return SimpleNamespace(stdout=self.outputs.pop(0), success=True, exit_code=0)

    def upload(self, path: str, data: bytes) -> bool:
        if self.ssh:
            self.uploads.append((path, data))
        return self.ssh


def test_installed_program_is_used_without_copying():
    runner = FakeRunner(NOW)
    assert secure_time.read(runner) == "2022-11-14 08:12:00 UTC"
    assert not runner.uploads


def test_missing_program_is_copied_to_tmp_only(monkeypatch):
    monkeypatch.setattr(remote_files, "read", lambda path: b"program")
    runner = FakeRunner("SECURETIME_MISSING\n", "COPY=written\n", NOW)
    assert secure_time.read(runner) == "2022-11-14 08:12:00 UTC"
    assert runner.uploads == [("/tmp/nac-securetime.tmp", b"program")]


def test_task_reads_and_sets_with_a_temporary_reader(monkeypatch):
    from nac_manager.actions.registry import get_action
    from nac_manager.models import ActionStatus, JournalEntry
    from nac_manager.tasks import get_task

    monkeypatch.setattr(remote_files, "read", lambda path: b"program")
    task = get_task("secure_clock")
    runner = FakeRunner("SECURETIME_MISSING\n", "COPY=written\n", NOW)
    assert task.read_current(runner) == "Secure clock: 2022-11-14 08:12:00 UTC (Unix 1668413520)"
    assert runner.uploads == [("/tmp/nac-securetime.tmp", b"program")]

    values = {"mode": "Set from Unix seconds", "unixsec": "123"}
    step, = task.active_steps(values)
    runner = FakeRunner("SECURETIME_MISSING\n", "COPY=written\n", NOW, "SECURETIME_SET=123")
    entry = get_action(step.action_id, runner).apply(JournalEntry(), **step.params(values))
    assert entry.status == ActionStatus.VERIFIED
    assert runner.uploads and secure_time.TMP_BIN in entry.commands[0]["command"]
    assert entry.commands[0]["command"].endswith('"$clock" -s 123')

    runner = FakeRunner("SECURETIME_MISSING\n", ssh=False)
    entry = get_action(step.action_id, runner).apply(JournalEntry(), **step.params(values))
    assert entry.status == ActionStatus.FAILED and not entry.commands


def test_firmware_read_without_update_unlock(monkeypatch):
    from nac_manager.tasks import get_task

    read = get_task("firmware_version").read_current
    record = "01" + "00" * 8 + "2a03212a" + "00" * 218
    output = f"PCLBLOB_LEN=231\nPCLBLOB_HEX={record}\n"
    monkeypatch.setattr(remote_files, "read", lambda path: {"/Data/mnt-wt/custom/bin/nac-pclblob": b"tool"}[path])
    runner = FakeRunner("PCLBLOB_MISSING\n", "COPY=written\n", output, output)
    assert read(runner) == "Stored firmware version: 42.03.33.42"
    assert read(runner) == "Stored firmware version: 42.03.33.42"
    assert runner.uploads == [("/tmp/nac-pclblob.tmp", b"tool")]
    with pytest.raises(ValueError, match="SSH"):
        read(FakeRunner("PCLBLOB_MISSING\n", ssh=False))
    with pytest.raises(ValueError, match="pclKeyReadData returned -1"):
        read(FakeRunner("PCLBLOB_ERROR=pclKeyReadData returned -1\n"))


def test_reasons_it_cannot_be_read(monkeypatch):
    def not_built(path):
        raise FileNotFoundError(path)

    monkeypatch.setattr(remote_files, "read", not_built)
    assert "isn't built yet" in secure_time.read(FakeRunner("SECURETIME_MISSING\n"))
    monkeypatch.setattr(remote_files, "read", lambda path: b"program")
    assert "needs SSH" in secure_time.read(FakeRunner("SECURETIME_MISSING\n", ssh=False))
    assert secure_time.parse("SECURETIME_ERROR=pclKeyReadData returned 0\n") == (
        "not read (pclKeyReadData returned 0)")
    assert "no answer" in secure_time.parse("")


async def test_dashboard_shows_the_secure_time(tmp_path):
    from nac_manager.tui.app import NACManagerApp
    from nac_manager.tui.dashboard import DashboardScreen
    from textual.widgets import Static

    cfg = AppConfig()
    cfg.journal.path = str(tmp_path / "j.db")
    app = NACManagerApp(cfg)
    async with app.run_test(size=(120, 40)) as pilot:
        app.manager._device_info = DeviceInfo(secure_time="2022-11-14 08:12:00 UTC")
        app.query_one(DashboardScreen)._update_device_info()
        await pilot.pause()
        assert "Secure time: 2022-11-14 08:12:00 UTC" in str(app.query_one("#info-content", Static).render())
