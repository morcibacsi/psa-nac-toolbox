"""The Dashboard's secure time: read with nac-securetime, from the NAC or a copy in /tmp."""

from __future__ import annotations

from types import SimpleNamespace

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
        return SimpleNamespace(stdout=self.outputs.pop(0), success=True)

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
