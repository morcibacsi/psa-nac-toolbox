"""PC-free setup bundle contract and the shell takeover/profile path."""

from __future__ import annotations

import hashlib
import io
import os
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import pytest

from nac_manager import setup_usb as su
from nac_manager.actions.setup_usb import (
    SETUP_APPS,
    SETUP_TASK,
    PrepareSetupUSB,
    describe_setup_values,
    setup_profile,
)

ROOT = Path(__file__).resolve().parents[2]
SH = shutil.which("sh")
needs_sh = pytest.mark.skipif(not SH, reason="no POSIX shell")


def _posix(path: Path) -> str:
    if sys.platform == "win32":
        found = shutil.which("cygpath")
        if not found:
            pytest.skip("cygpath is needed to pass paths to the POSIX shell")
        return subprocess.run([found, "-u", str(path)], capture_output=True, text=True, check=True).stdout.strip()
    return path.as_posix()


def _shell_env(root: Path) -> dict[str, str]:
    env = os.environ.copy()
    if sys.platform == "win32":
        # Git for Windows keeps the useful POSIX tools outside the normal PATH.
        dirs = [Path(r"C:\Program Files\Git\usr\bin"), Path(r"C:\Program Files\Git\bin")]
        env["PATH"] = ":".join(_posix(p) for p in dirs) + ":" + env.get("PATH", "")
    return env


def _tar_bytes(entries: list[tuple[str, bytes, int]]) -> bytes:
    return su.archive_bytes(entries, 1_700_000_000)


def _write_tar(path: Path, entries: list[tuple[str, bytes, int]]) -> None:
    path.write_bytes(_tar_bytes(entries))


# --- profiles -------------------------------------------------------------------------

def test_example_profile_is_valid_and_covers_the_config_apps():
    profile = su.load_profile(ROOT / "manager" / "setup-profile.example.toml")
    assert set(profile) == {"appserver", "topswipe", "aanav", "aawifi", "aafs", "aatemp", "speedlimit", "texts", "updateunlock"}
    assert profile["topswipe"] == {"ENABLED": 1, "AXIS": "y", "STEP_PX": 80}


def test_profile_renders_only_the_selected_keys():
    patches = su.render_profile({
        "topswipe": {"ENABLED": True, "AXIS": "y"},
        "aanav": {"ENABLED": 1, "MAP": ["a>b", "c>d"]},
        "speedlimit": {"ENABLED": "1"},
    })
    assert patches["etc/topswipe.conf"] == b"ENABLED=1\nAXIS=y\n"
    assert patches["etc/aanav.conf"] == b"ENABLED=1\nMAP=a>b\nMAP=c>d\n"
    assert patches["etc/speedlimit.conf"] == b"ENABLED=1\n"
    # settings that are gone: an older profile still works
    patches = su.render_profile({"aanav": {"ENABLED": 1, "CLUSTER": 1, "QUIET_NAV": 0}, "aafs": {"FULLSCREEN": 1, "HIDE_COLUMNS": 1}})
    assert patches["etc/aanav.conf"] == b"ENABLED=1\n" and patches["etc/aafs.conf"] == b"FULLSCREEN=1\n"


@pytest.mark.parametrize("text, message", [
    ("[other]\nx=1\n", "unknown top-level"),
    ("[settings.nope]\nENABLED=1\n", "known apps"),
    ("[settings.topswipe]\nNOPE=1\n", "unknown setting"),
    ("[settings.topswipe]\nZONE_X0=1800\nZONE_X1=100\n", "greater than ZONE_X0"),
    ("[settings.aawifi]\nWIRELESS=3\n", "0 or 1"),
    ("[settings.aawifi]\nSSID=\"bad name\"\n", "1-32 characters"),
])
def test_invalid_profiles_are_refused(text, message):
    with pytest.raises(su.SetupError, match=message):
        su.parse_profile_text(text)


@pytest.mark.parametrize("value", [True, False, 0, 1, "0", "1"])
def test_boolean_settings_accept_toml_bools_and_bits(value):
    assert su.render_profile({"aafs": {"FULLSCREEN": value}}).keys() == {"etc/aafs.conf"}


def test_profile_names_only_apps_in_the_bundle():
    with pytest.raises(su.SetupError, match="unselected"):
        su.build_setup_bundle(apps=["topswipe"], version=2,
                              profile={"aanav": {"ENABLED": 1}})


# --- app selection and bundle layout --------------------------------------------------

def test_selected_apps_include_dependencies_and_never_the_updater():
    assert su.resolve_apps(["aawifi"]) == ("aanav", "aawifi")
    assert "appserver" in su.resolve_apps(["speedlimit"])
    everything = su.resolve_apps(None)
    assert "usbupdate" not in everything and "topswipe" in everything and "appserver" in everything
    assert su.resolve_apps([]) == ()
    with pytest.raises(su.SetupError, match="unknown app"):
        su.resolve_apps(["not-an-app"])


def test_prepare_usb_writes_the_stable_envelope_and_bundle(tmp_path):
    profile = {"topswipe": {"ENABLED": 1, "AXIS": "y"}}
    result = su.prepare_usb(tmp_path, apps=["topswipe"], version=42, profile=profile, mtime=1_700_000_000)
    env = tmp_path / "nac-setup"
    assert result.envelope == env
    assert (env / "FORMAT").read_bytes() == b"1\n"
    data = (env / "setup.tar.gz").read_bytes()
    assert result.sha256 == hashlib.sha256(data).hexdigest()
    assert (env / "SHA256").read_text(encoding="ascii") == result.sha256 + "\n"
    assert result.apps == ("topswipe",)
    assert result.profile_files == ("etc/topswipe.conf",)

    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        members = {m.name: m for m in archive.getmembers()}
        assert members["FORMAT"].isfile()
        assert members["FORMAT"].mode == 0o644
        assert members["run.sh"].mode == 0o755
        assert members["updater.sh"].mode == 0o755
        assert "merge_conf.awk" in members
        assert "boot/start.sh" in members and "boot/nac-custom.service" in members
        assert "nac-update-topswipe-42.tar.gz" in members
        assert "packages/nac-update-topswipe-42.tar.gz" not in members
        assert "nac-update-usbupdate-42.tar.gz" not in members
        assert "profile/FILES" in members and "profile/APPLY" not in members
        assert archive.extractfile("profile/etc/topswipe.conf").read() == b"ENABLED=1\nAXIS=y\n"
        package = archive.extractfile("nac-update-topswipe-42.tar.gz").read()
    with tarfile.open(fileobj=io.BytesIO(package), mode="r:gz") as archive:
        names = set(archive.getnames())
        assert "APP" in names and "VERSION" in names and "etc/topswipe.conf" in names
        assert archive.extractfile("APP").read() == b"topswipe\n"
        assert archive.extractfile("VERSION").read() == b"42\n"


def test_bundle_is_reproducible_and_no_extra_apps_works(tmp_path):
    a = su.prepare_usb(tmp_path / "a", apps=["topswipe"], version=7, mtime=100)
    b = su.prepare_usb(tmp_path / "b", apps=["topswipe"], version=7, mtime=100)
    assert a.sha256 == b.sha256
    empty = su.prepare_usb(tmp_path / "c", apps=[], version=7, mtime=100)
    with tarfile.open(empty.envelope / "setup.tar.gz") as archive:
        names = archive.getnames()
    assert not any(name.startswith("nac-update-") for name in names)
    assert not any(name.startswith("profile/") for name in names)


def test_prepare_usb_replaces_only_when_forced(tmp_path):
    first = su.prepare_usb(tmp_path, apps=[], version=1, mtime=1)
    (tmp_path / "nac-setup" / "KEEP").write_text("old", encoding="ascii")
    with pytest.raises(su.SetupError, match="already exists"):
        su.prepare_usb(tmp_path, apps=[], version=2, mtime=2)
    assert (tmp_path / "nac-setup" / "KEEP").exists()
    second = su.prepare_usb(tmp_path, apps=[], version=2, mtime=2, force=True)
    assert second.version == 2 and not (tmp_path / "nac-setup" / "KEEP").exists()
    assert not (tmp_path / "nac-setup.old").exists()
    assert not (tmp_path / ".nac-setup.tmp").exists()


def test_default_version_never_blocks_a_later_release(tmp_path, monkeypatch):
    # The updater refuses a release older than an installed app.
    monkeypatch.setattr(su, "RELEASE", "")
    assert su.prepare_usb(tmp_path / "a", apps=[]).version == 0
    monkeypatch.setattr(su, "RELEASE", "24")
    assert su.prepare_usb(tmp_path / "b", apps=[]).version == 24


def test_prepare_usb_recovers_from_an_interrupted_write(tmp_path):
    for name in (".nac-setup.tmp", "nac-setup.old", "nac-setup"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "LEFT").write_text("x", encoding="ascii")
    su.prepare_usb(tmp_path, apps=[], version=1, mtime=1, force=True)
    assert [p.name for p in tmp_path.iterdir()] == ["nac-setup"]
    assert not (tmp_path / "nac-setup" / "LEFT").exists()


# --- NAC-side shell pieces ------------------------------------------------------------

def _shell_script(tmp_path: Path, body: str) -> subprocess.CompletedProcess[str]:
    assert SH is not None
    path = tmp_path / "check.sh"
    path.write_text("#!/bin/sh\n" + body, encoding="ascii", newline="\n")
    return subprocess.run([SH, _posix(path)], env=_shell_env(tmp_path), cwd=tmp_path,
                          capture_output=True, text=True, timeout=60)


@needs_sh
def test_merge_awk_preserves_comments_unselected_keys_and_repeated_keys(tmp_path):
    if not shutil.which("awk"):
        pytest.skip("no awk with the POSIX shell")
    target = tmp_path / "app.conf"
    target.write_text("# keep this comment\nENABLED=0  # old value\nOTHER=5\nMAP=old>one\nMAP=old>two\n",
                      encoding="ascii", newline="\n")
    patch = tmp_path / "patch"
    patch.write_text("ENABLED=1\nMAP=new>one\nMAP=new>two\nNEW=yes\n", encoding="ascii", newline="\n")
    awk = shutil.which("awk")
    result = subprocess.run([awk, "-f", str(su.MERGE_AWK), "-v", f"patch={_posix(patch)}", _posix(target)],
                            capture_output=True, text=True, env=_shell_env(tmp_path))
    assert result.returncode == 0, result.stderr
    assert result.stdout == "# keep this comment\nENABLED=1\nOTHER=5\nMAP=new>one\nMAP=new>two\nNEW=yes\n"


def _synthetic_app_setup(base: Path) -> Path:
    """A harmless alpha app + profile, using relative CUSTOM paths."""
    setup = base / "setup"
    for folder in (setup, setup / "profile" / "etc"):
        folder.mkdir(parents=True, exist_ok=True)
    # A normal update package with a known default config.
    package = _tar_bytes([
        ("APP", b"alpha\n", 0o644),
        ("VERSION", b"3\n", 0o644),
        ("etc/alpha.conf", b"# default alpha config\nENABLED=0\nMODE=x\nKEEP=42\n", 0o644),
        ("bin/alpha", b"alpha program\n", 0o755),
        ("start.d/80-alpha.sh", b'#!/bin/sh\necho "started STATE=$STATE $(grep ENABLED "$CUSTOM/etc/alpha.conf")" >> "$CUSTOM/alpha.started"\n', 0o755),
    ])
    (setup / "nac-update-alpha-3.tar.gz").write_bytes(package)
    shutil.copyfile(su.MERGE_AWK, setup / "merge_conf.awk")
    (setup / "profile" / "FILES").write_text("etc/alpha.conf\n", encoding="ascii", newline="\n")
    (setup / "profile" / "etc" / "alpha.conf").write_text("ENABLED=1\nADDED=yes\n", encoding="ascii", newline="\n")
    return setup


def _synthetic_bundle(base: Path) -> bytes:
    """The same tiny app, but as the complete manager bundle."""
    setup = _synthetic_app_setup(base)
    entries: list[tuple[str, bytes, int]] = [
        ("FORMAT", su.FORMAT_LINE.encode(), 0o644),
        ("VERSION", b"3\n", 0o644),
        ("run.sh", su.RUN_SH.read_bytes(), 0o755),
        ("updater.sh", (ROOT / "nac" / "apps" / "usbupdate" / "start.d" / "40-usbupdate.sh").read_bytes(), 0o755),
        ("merge_conf.awk", su.MERGE_AWK.read_bytes(), 0o644),
        ("boot/start.sh", (ROOT / "nac" / "system" / "startup" / "Data" / "mnt-wt" / "custom" / "start.sh").read_bytes(), 0o755),
        ("boot/nac-custom.service",
         (ROOT / "nac" / "system" / "startup" / "etc" / "systemd" / "system" / "nac-custom.service").read_bytes(), 0o644),
        ("nac-update-alpha-3.tar.gz", (setup / "nac-update-alpha-3.tar.gz").read_bytes(), 0o644),
        ("profile/FILES", (setup / "profile" / "FILES").read_bytes(), 0o644),
        ("profile/etc/alpha.conf", (setup / "profile" / "etc" / "alpha.conf").read_bytes(), 0o644),
    ]
    return su.archive_bytes(entries, 1_700_000_000)


@needs_sh
def test_apply_setup_installs_packages_merges_only_profile_keys_and_is_idempotent(tmp_path):
    if not shutil.which("awk"):
        pytest.skip("no awk with the POSIX shell")
    setup = _synthetic_app_setup(tmp_path)
    custom = tmp_path / "custom"
    state = tmp_path / "state"
    log = tmp_path / "log"
    for folder in (custom / "start.d", state, log):
        folder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "nac" / "apps" / "usbupdate" / "start.d" / "40-usbupdate.sh",
                    custom / "start.d" / "40-usbupdate.sh")
    env = _shell_env(tmp_path)
    env.update(CUSTOM=_posix(custom), STATE=_posix(state), LOGDIR=_posix(log))
    # Arbitrary pre-existing settings from an earlier install must survive.
    (custom / "etc").mkdir()
    (custom / "etc" / "alpha.conf").write_text("# my existing comment\nENABLED=0\nMODE=z\nKEEP=7\n",
                                               encoding="ascii", newline="\n")
    cmd = [SH, _posix(custom / "start.d" / "40-usbupdate.sh"), "--apply-setup", _posix(setup)]
    first = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=60)
    assert first.returncode == 0, first.stdout + first.stderr
    conf = (custom / "etc" / "alpha.conf").read_text(encoding="ascii")
    assert conf == "# my existing comment\nENABLED=1\nMODE=z\nKEEP=7\nADDED=yes\n"
    assert (custom / "etc" / "alpha.conf.nac-profile.bak").read_text(encoding="ascii") == (
        "# my existing comment\nENABLED=0\nMODE=z\nKEEP=7\n")
    assert (custom / "apps" / "alpha" / "VERSION").read_text().strip() == "3"
    assert (custom / "bin" / "alpha").exists()
    # Started once, with the new settings, and without the setup's STATE: the
    # Update unlock app has a STATE of its own.
    deadline = time.monotonic() + 10
    while not (custom / "alpha.started").exists() and time.monotonic() < deadline:
        time.sleep(0.1)
    time.sleep(1)
    assert (custom / "alpha.started").read_text().splitlines() == ["started STATE= ENABLED=1"]
    result = (setup / "nac-update-result.txt").read_text()
    assert "NAC setup" in result and "alpha: installed 3" in result and "settings etc/alpha.conf: updated" in result
    assert "NAC setup" in (custom / "update.log").read_text()

    # A second try (the loader's, after a failure) installs it all again and
    # leaves the settings and the first try's backup alone.
    second = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=60)
    assert second.returncode == 0, second.stdout + second.stderr
    result2 = (setup / "nac-update-result.txt").read_text()
    assert "alpha: installed 3" in result2 and "settings etc/alpha.conf: unchanged" in result2
    assert (custom / "etc" / "alpha.conf").read_text() == conf
    assert "ENABLED=0" in (custom / "etc" / "alpha.conf.nac-profile.bak").read_text()


@needs_sh
def test_permanent_updater_ignores_a_nac_setup_envelope(tmp_path):
    """The setup is applied once, by the loader: a stick left in the car must
    not put its settings and apps back at every start."""
    archive = _synthetic_bundle(tmp_path / "build")
    media = tmp_path / "media" / "STICK1"
    envdir = media / "nac-setup"
    envdir.mkdir(parents=True)
    (envdir / "setup.tar.gz").write_bytes(archive)
    (envdir / "FORMAT").write_bytes(b"1\n")
    (envdir / "SHA256").write_bytes((hashlib.sha256(archive).hexdigest() + "\n").encode("ascii"))
    custom = tmp_path / "custom"; state = tmp_path / "state"; log = tmp_path / "log"; rootfs = tmp_path / "rootfs"
    (custom / "start.d").mkdir(parents=True)
    for folder in (state, log, rootfs):
        folder.mkdir()
    shutil.copyfile(ROOT / "nac" / "apps" / "usbupdate" / "start.d" / "40-usbupdate.sh",
                    custom / "start.d" / "40-usbupdate.sh")
    env = _shell_env(tmp_path)
    if sys.platform == "win32":
        env["MSYS"] = "winsymlinks:nativestrict"
    env.update(MEDIA=_posix(tmp_path / "media"), CUSTOM=_posix(custom), STATE=_posix(state),
               LOGDIR=_posix(log), ROOTFS=_posix(rootfs), SETTLE="0", INTERVAL="0.1",
               MOUNTINFO=_posix(tmp_path / "mountinfo"), SYSBLOCK=_posix(tmp_path / "sysblock"))
    (tmp_path / "mountinfo").write_text("", encoding="ascii")
    cmd = [SH, _posix(custom / "start.d" / "40-usbupdate.sh"), "--once"]
    first = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=60)
    assert first.returncode == 0, first.stdout + first.stderr
    assert not (custom / "apps" / "alpha").exists()
    assert not (custom / "etc" / "alpha.conf").exists()
    assert not (media / "nac-update-result.txt").exists()
    assert not (custom / "update.log").exists()


@needs_sh
def test_handoff_run_sh_takes_over_then_loader_can_retire(tmp_path):
    """Full first-run shell path: install updater/boot hook, start detached
    updater, write retire. Uses only the temporary ROOTFS and a local setsid
    shim; no live NAC paths are touched. The spawned test updater is killed."""
    if not shutil.which("awk") or sys.platform != "win32":
        # The Linux build machine has real setsid and /proc; this local test is
        # for the Windows Git-Bash host where setsid needs the tiny shim.
        if not shutil.which("awk"):
            pytest.skip("no awk")
        if sys.platform != "win32":
            pytest.skip("covered by tools/test_usbupdate.py on BusyBox")
    result = su.prepare_usb(tmp_path / "drive", apps=[], version=9, mtime=1_700_000_000)
    extracted = tmp_path / "extracted"
    with tarfile.open(result.envelope / "setup.tar.gz") as archive:
        archive.extractall(extracted, filter="data" if sys.version_info >= (3, 12) else None)
    custom = tmp_path / "custom"; state = tmp_path / "state"; log = tmp_path / "log"
    rootfs = tmp_path / "rootfs"; bb = tmp_path / "bb"
    for folder in (custom, state, log, rootfs, bb):
        folder.mkdir()
    # Git Bash on Windows has no setsid executable. The production code uses
    # real setsid(1) on the NAC; the shim only lets this local shell test run.
    (bb / "setsid").write_text("#!/bin/sh\nexec \"$@\"\n", encoding="ascii", newline="\n")
    env = _shell_env(tmp_path)
    env.update(CUSTOM=_posix(custom), STATE=_posix(state), LOGDIR=_posix(log), ROOTFS=_posix(rootfs),
               NAC_SETUP_DRIVE=_posix(tmp_path / "drive"))
    env["PATH"] = _posix(bb) + ":" + env["PATH"]
    try:
        run = subprocess.run([SH, _posix(extracted / "run.sh")], env=env, capture_output=True, text=True, timeout=60)
        assert run.returncode == 0, run.stdout + run.stderr + (log / "setup.log").read_text(errors="replace")
        assert (extracted / "retire").exists()
        assert (custom / "start.d" / "40-usbupdate.sh").exists()
        assert (custom / "start.sh").exists()
        assert (custom / "apps" / "usbupdate" / "VERSION").read_text().strip() == "9"
        assert (rootfs / "etc" / "systemd" / "system" / "nac-custom.service").exists()
        wants = rootfs / "etc" / "systemd" / "system" / "lazy.target.wants" / "nac-custom.service"
        assert wants.exists()
        # Git Bash without native symlink support copies the target instead.
        if sys.platform != "win32":
            assert wants.is_symlink()
        pidfile = state / "nac-usbupdate.pid"
        assert pidfile.exists() and int(pidfile.read_text().strip()) > 0
        assert (tmp_path / "drive" / "nac-update-result.txt").exists()
        assert (log / "40-usbupdate.log").exists()
    finally:
        pidfile = state / "nac-usbupdate.pid"
        if pidfile.exists():
            pid = pidfile.read_text().strip()
            if pid.isdigit():
                subprocess.run([SH, "-c", f"kill {pid} 2>/dev/null"], env=env, timeout=10,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# --- the Tasks-tab action --------------------------------------------------------------

def test_setup_task_is_host_only_and_exposes_apps_and_settings():
    from nac_manager.tasks import get_task

    task = get_task(SETUP_TASK)
    assert task.name == "Prepare PC-free setup USB"
    assert not task.needs_console()
    assert task.danger().value == "low"
    names = [p.name for p in task.params]
    assert names[:2] == ["dest", "force"]
    assert task.params[0].type == "folder"
    for app in SETUP_APPS:
        assert f"include_{app}" in names
        if app in {"appserver", "topswipe", "aanav", "aawifi", "aafs", "aatemp", "speedlimit", "texts", "updateunlock"}:
            assert f"configure_{app}" in names
    for name in ("set_topswipe_enabled", "set_topswipe_axis", "set_aanav_map", "set_aawifi_ssid",
                 "set_aafs_fullscreen", "set_appserver_phone", "set_speedlimit_log",
                 "set_updateunlock_enabled"):
        assert name in names


def _setup_values(tmp_path: Path, **overrides):
    from nac_manager.tasks import coerce_values, get_task
    task = get_task(SETUP_TASK)
    raw = {p.name: p.default for p in task.params}
    raw["dest"] = str(tmp_path)
    raw.update(overrides)
    values, errors = coerce_values(task, raw)
    return values, errors


def test_setup_task_validates_settings_opt_in_and_existing_envelope(tmp_path):
    values, errors = _setup_values(tmp_path, include_topswipe=False, configure_topswipe=True)
    assert "Include Swipe volume" in errors["configure_topswipe"]
    values, errors = _setup_values(tmp_path, configure_topswipe=True,
                                    set_topswipe_zone_x0=1800, set_topswipe_zone_x1=100)
    assert "greater than ZONE_X0" in errors["configure_topswipe"]

    # After a first write the same folder is refused until Replace is ticked.
    su.prepare_usb(tmp_path, apps=[], version=1, mtime=1)
    values, errors = _setup_values(tmp_path)
    assert "already exists" in errors["force"]
    values, errors = _setup_values(tmp_path, force=True)
    assert errors == {}


def test_setup_task_action_writes_selected_apps_and_profile(tmp_path):
    import nac_manager.app  # noqa: F401
    from nac_manager.actions.registry import get_action_class
    from nac_manager.models import ActionStatus, JournalEntry

    overrides = {f"include_{app}": False for app in SETUP_APPS}
    overrides.update({
        "include_topswipe": True,
        "configure_topswipe": True,
        "set_topswipe_enabled": True,
        "set_topswipe_axis": "y",
    })
    values, errors = _setup_values(tmp_path, **overrides)
    assert errors == {}
    profile = setup_profile(values)
    assert set(profile) == {"topswipe"}
    assert profile["topswipe"]["ENABLED"] is True and profile["topswipe"]["AXIS"] == "y"
    summary = describe_setup_values(values)
    assert "Swipe volume" in summary and "App service" not in summary and "ENABLED" in summary

    action = get_action_class(SETUP_TASK)(None)  # no runner: host-only task
    assert action.check(**values) == []
    journal = action.apply(JournalEntry(action_name=SETUP_TASK), **values)
    assert journal.status == ActionStatus.VERIFIED, journal.error
    envelope = tmp_path / "nac-setup"
    assert (envelope / "FORMAT").read_bytes() == b"1\n"
    assert (envelope / "setup.tar.gz").exists()
    with tarfile.open(envelope / "setup.tar.gz") as archive:
        names = archive.getnames()
        assert any(n.startswith("nac-update-topswipe-") for n in names)
        assert not any(n.startswith("nac-update-appserver-") for n in names)
        patch = archive.extractfile("profile/etc/topswipe.conf").read().decode()
        assert "ENABLED=1" in patch and "AXIS=y" in patch
        assert archive.extractfile("profile/FILES").read() == b"etc/topswipe.conf\n"
    assert journal.after_state["envelope"] == str(envelope)
    assert action.check(**values)  # now exists and Replace is false


def test_setup_task_dependencies_are_included_and_previewed(tmp_path):
    overrides = {f"include_{app}": False for app in SETUP_APPS}
    overrides.update({"include_aawifi": True, "configure_aawifi": True, "set_aawifi_wireless": True})
    values, errors = _setup_values(tmp_path, **overrides)
    assert errors == {}
    assert "Android Auto turns" in describe_setup_values(values)
    action = PrepareSetupUSB(None)
    plan = action.plan(**values)
    assert "Wireless Android Auto" in plan.description and "Android Auto turns" in plan.description
    assert "settings: aawifi.WIRELESS=True" in plan.host_commands
