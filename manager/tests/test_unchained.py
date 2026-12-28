"""External patches (NAC UNCHAINED). The package here is made up, with the
layout of a real release: none of the author's scripts run in these tests."""

from __future__ import annotations

import io
import shutil
import subprocess
import time
import zipfile
from pathlib import Path

import pytest

from nac_manager import external
from nac_manager import unchained as un
from nac_manager.config import AppConfig
from nac_manager.external import ExternalError
from nac_manager.models import ActionStatus, CommandResult
from tests.conftest import settle

SH = shutil.which("sh")
needs_sh = pytest.mark.skipif(not SH or not all(map(shutil.which, ("tar", "sha256sum", "awk"))),
                              reason="no POSIX tools")
COMMIT, OTHER = "a" * 64, "b" * 40

DETECT = """fw_detect() { FW_VERSION=$(cat "$NACU_ROOT/fw"); FW_NAME=NAC_$FW_VERSION; }
# NACU_FW_OK
"""
INSTALL = """#!/bin/sh
# --no-reboot fw_confirm NACU_FEATURE_ANSWER
n=NN; f="$NACU_ROOT/opt/nac-unchained/features/$n-x"
[ "$NACU_FW_OK" = "$(cat "$NACU_ROOT/fw")" ] || { echo "wrong firmware"; exit 1; }
[ "$1" = --no-reboot ] || exit 1
if read -r x; then echo "input: $x"; fi
if [ -f "$NACU_ROOT/refuse$n" ]; then rm "$NACU_ROOT/refuse$n"; echo "$n refuses once"; exit 1; fi
if [ -f "$NACU_ROOT/broken$n" ]; then echo "$n is broken"; exit 1; fi
[ -f "$NACU_ROOT/slow" ] && sleep 3
mkdir -p "$f"; echo "installed $n answer=$NACU_FEATURE_ANSWER"
"""
UNINSTALL = """#!/bin/sh
# --no-reboot
rm -rf "$NACU_ROOT/opt/nac-unchained/features/NN-x"; echo "removed NN"
"""


def files() -> dict[str, str]:
    out = {"README.md": "x", "_framework/install-framework.sh": "echo\n", "_framework/fw-detect.sh": DETECT,
           "third_party/big.bin": "x" * 1000}
    for n, folder, about, apply in (
            ("02", "02_Wireless", "FIRMWARE=44.1 44.2", "preload/oip-pi-androidauto.service"),
            ("03", "03_Full", "FIRMWARE=44.1", ""),
            ("04", "04_Nav", "FIRMWARE=44.1\nALT=06", ""),
            ("06", "06_Map", "FIRMWARE=44.1\nASK=Which?\nASK_ANSWERS=1 2\nASK_1=round\nASK_2=wide\nASK_ENTER=as it is", ""),
            ("07", "07_Less", "FIRMWARE=44.1 44.2", "")):
        out[f"{folder}/about.txt"] = f"# a comment = x\nNAME=Feature {n}\nINFO=does {n}\n{about}\n"
        out[f"{folder}/install.sh"] = INSTALL.replace("NN", n)
        out[f"{folder}/uninstall.sh"] = UNINSTALL.replace("NN", n)
        out[f"{folder}/check-clean.sh"] = f"echo clean {n}\n"
        out[f"{folder}/payload/feature-apply.sh"] = f"# {apply}\n"
        out[f"{folder}/images/a.webp"] = "picture"
    return out


def make_zip(path: Path, content: dict[str, str], commit: str = COMMIT) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        for name, text in content.items():
            z.writestr(f"nac_unchained-x/{name}", text)
        z.comment = commit.encode()
    return path


@pytest.fixture
def zip_path(tmp_path):
    return make_zip(tmp_path / "v9.zip", files())


@pytest.fixture
def release(zip_path):
    return un.load_release(zip_path)


# --- the release -----------------------------------------------------------------

def test_a_release_is_read(release):
    assert (release.tag, release.commit, release.known) == ("v9", COMMIT, False)
    assert list(release.features) == ["02", "03", "04", "06", "07"]
    f = release.features["06"]
    assert (f.title, f.info, f.ask) == ("06 Feature 06", "does 06", "Which?")
    assert f.answers == (("1", "round"), ("2", "wide")) and f.ask_enter == "as it is"
    assert [n for n, x in release.features.items() if x.hooks] == ["02"]
    assert not any(x.problem for x in release.features.values())


def test_the_bundle_has_only_what_is_needed(release):
    import tarfile
    with tarfile.open(fileobj=io.BytesIO(release.bundle(["07"]))) as tar:
        names = tar.getnames()
    assert {n.split("/")[0] for n in names} == {"_framework", "07_Less"}
    assert not any("images" in n for n in names)


def test_unusable_zips_are_refused(tmp_path):
    good = files()
    for name, content, commit in (
            ("no commit", good, "hello"), ("no framework", {k: v for k, v in good.items() if "_framework" not in k}, COMMIT),
            ("path", {**good, "../evil.sh": "x"}, COMMIT), ("cr", {**good, "07_Less/install.sh": "a\r\n"}, COMMIT),
            ("twice", {**good, "07_More/about.txt": "NAME=x"}, COMMIT), ("empty", {}, COMMIT)):
        with pytest.raises(ExternalError):
            un.load_release(make_zip(tmp_path / f"{name}.zip", content, commit))
    (tmp_path / "text.zip").write_text("no zip")
    with pytest.raises(ExternalError):
        un.load_release(tmp_path / "text.zip")


def packed() -> dict[str, str]:
    """As since v2.0: payload/ is in pack.bin, only uninstall.sh still names the service."""
    out = {k: v for k, v in files().items() if "/payload/" not in k}
    for n, folder in (("02", "02_Wireless"), ("03", "03_Full"), ("07", "07_Less")):
        out[f"{folder}/pack.bin"] = "?" * 100
    out["02_Wireless/uninstall.sh"] += "SHARED=/etc/systemd/system/oip-pi-androidauto.service.d/zz-nacu-preload.conf\n"
    return out


def test_a_packed_feature_still_clashes(tmp_path):
    r = un.load_release(make_zip(tmp_path / "v10.zip", packed()))
    assert [n for n, x in r.features.items() if x.hooks] == ["02"]
    assert not any(x.problem for x in r.features.values())


def test_a_feature_with_another_kind_of_installer_cannot_be_chosen(tmp_path):
    content = files()
    content["07_Less/install.sh"] = "echo hello\n"
    content["06_Map/install.sh"] = "# --no-reboot fw_confirm\n"
    r = un.load_release(make_zip(tmp_path / "a.zip", content))
    assert r.features["07"].problem and r.features["06"].problem and not r.features["02"].problem
    assert un.plan_install(r, ["07"], un.Status(firmware="44.1")).errors


# --- the rules ---------------------------------------------------------------------

def test_only_on_its_firmware(release):
    assert not un.plan_install(release, ["03"], un.Status(firmware="44.1")).errors
    for firmware in ("44.2", "unknown", ""):
        assert "firmware" in un.plan_install(release, ["03"], un.Status(firmware=firmware)).errors[0]


def test_alternatives(release):
    st = un.Status(firmware="44.1")
    assert any("alternatives" in e for e in un.plan_install(release, ["04", "06"], st).errors)
    st = un.Status(firmware="44.1", installed={"06": True}, releases={"06": ("v9", COMMIT)})
    assert "remove that first" in un.plan_install(release, ["04"], st).errors[0]
    st = un.Status(firmware="44.1", installed={"04": True}, releases={"04": ("v9", COMMIT)})
    assert "remove that first" in un.plan_install(release, ["06"], st).errors[0]


def test_clashes_with_our_apps(release):
    for ours, blocked in ((["aanav"], {"02"}), (["aawifi"], {"02"}), (["aafs"], {"02", "03"})):
        st = un.Status(firmware="44.1", ours=ours)
        assert {n for n in release.features if un.problems(release, n, st)} == blocked


def test_no_mixed_releases(release):
    st = un.Status(firmware="44.1", installed={"02": True, "03": True, "07": False},
                   releases={"02": ("v8", OTHER), "03": ("v9", COMMIT)})
    plan = un.plan_install(release, ["06"], st)
    assert (plan.numbers, plan.added, plan.errors) == (["02", "06", "07"], ["02", "07"], [])
    st.installed["11"] = True
    assert "not in this release" in un.plan_install(release, ["06"], st).errors[0]


def test_versions():
    assert un.version("Nac_Unchained_v.1.0") == un.version("v1") < un.version("Nac_Unchained_v1.6")
    assert un.version("v1.9") < un.version("v1.10") < un.version("Nac_Unchained_v2.0")
    assert un.version("1234567890") == un.version("") == ()


def test_no_older_release_over_a_newer_one(release):
    def status(tag):
        return un.Status(firmware="44.1", installed={"02": True, "07": True},
                         releases={"02": (tag, OTHER), "07": ("v9", COMMIT)})

    error, = un.plan_install(release, ["03"], status("v10")).errors  # release is v9
    assert error.startswith("02 came from a newer release (v10) than v9: remove it first")
    assert un.newer_installed(release, status("v10"), ["02", "07"]) == {"02": "v10"}
    for tag in ("v8", "v9", "1234567890"):
        assert not un.plan_install(release, ["03"], status(tag)).errors


def test_room(release):
    assert "room" in un.plan_install(release, ["07"], un.Status(firmware="44.1", free=10)).errors[0]


# --- on the "NAC": our script for real, in a local sh ----------------------------------

class LocalNac:
    """Runs commands in a local sh, with /tmp/nac-external under *root*."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.silent = 0  # so many answers get lost
        (root / "opt").mkdir(parents=True)
        (root / "fw").write_text("44.1")
        # A drive letter would be a host name to tar
        self.posix = subprocess.run([SH, "-c", "pwd"], cwd=root, capture_output=True).stdout.decode().strip()
        (root / "bin").mkdir()
        if not shutil.which("setsid"):  # Git for Windows has none
            (root / "bin" / "setsid").write_text('#!/bin/sh\nexec "$@"\n', newline="\n")

    ssh_target = ""

    def close(self) -> None:
        pass

    def run(self, command: str, timeout: float = 10.0) -> CommandResult:
        if self.silent and "progress" in command:
            self.silent -= 1
            raise ConnectionError("Wi-Fi is gone")
        command = command.replace("/tmp/nac-external", f"{self.posix}/work")
        p = subprocess.run([SH, "-c", f'export NACU_ROOT="{self.posix}" PATH="$PATH:{self.posix}/bin"\n{command}'],
                           capture_output=True, timeout=60)
        return CommandResult(command, p.returncode, p.stdout.decode().strip())

    def upload(self, path: str, data: bytes) -> bool:
        Path(path.replace("/tmp/nac-external", f"{self.root}/work")).write_bytes(data)
        return True


@pytest.fixture
def nac(tmp_path, monkeypatch):
    monkeypatch.setattr(un, "POLL", 0.1)
    return LocalNac(tmp_path / "nac")


def do(nac, action_id: str, zip_path: Path, features: list[str], **kwargs):
    from nac_manager.actions.registry import get_action
    from nac_manager.models import JournalEntry
    import nac_manager.actions.unchained  # noqa: F401
    action = get_action(action_id, nac)
    action.uploader = nac
    log: list[str] = []
    entry = action.apply(JournalEntry(action_name=action_id), source=str(zip_path), features=features,
                         log=log.append, **kwargs)
    return entry, log


@needs_sh
def test_install_update_check_and_remove(nac, zip_path, release, tmp_path):
    st = un.read_status(nac, release, nac)
    assert (st.installed, st.firmware, st.firmware_name, st.busy) == ({}, "44.1", "NAC_44.1", False)
    assert st.free > 0

    entry, log = do(nac, "unchained_install", zip_path, ["06", "07"], answers={"06": "2"})
    assert entry.status == ActionStatus.VERIFIED, (entry.error, log)
    assert "installed 06 answer=2" in log and "installed 07 answer=" in log
    assert not any("input:" in line or line.startswith("@@") for line in log)
    st = un.read_status(nac, release, nac)
    assert st.installed == {"06": True, "07": True} and st.releases["06"] == ("v9", COMMIT)
    assert not (nac.root / "work/nac-unchained/package").exists()  # nothing big stays in /tmp

    # the next release: the other one comes along
    newer = make_zip(tmp_path / "v10.zip", files(), OTHER)
    entry, log = do(nac, "unchained_install", newer, ["07"])
    assert entry.after_state["done"] == "06 07"
    assert un.read_status(nac, release, nac).releases == {"06": ("v10", OTHER), "07": ("v10", OTHER)}

    entry, log = do(nac, "unchained_remove", newer, ["06"])
    assert entry.status == ActionStatus.VERIFIED and "removed 06" in log
    st = un.read_status(nac, release, nac)
    assert list(st.installed) == list(st.releases) == ["07"]
    entry, log = do(nac, "unchained_check", newer, ["06"])
    assert entry.status == ActionStatus.VERIFIED and "clean 06" in log


@needs_sh
def test_a_failure_is_tried_once_more_and_reported(nac, zip_path):
    (nac.root / "refuse02").write_text("")
    (nac.root / "broken03").write_text("")
    entry, log = do(nac, "unchained_install", zip_path, ["02", "03", "07"])
    assert entry.status == ActionStatus.PARTIALLY_APPLIED and "03" in entry.error
    assert entry.after_state["done"].split() == ["07", "02"] and entry.after_state["failed"] == "03"
    assert log.count("03 is broken") == 2


@needs_sh
def test_a_job_outlives_the_connection(nac, zip_path, release):
    (nac.root / "slow").write_text("")
    nac.silent = 5
    entry, log = do(nac, "unchained_install", zip_path, ["07"])
    assert entry.status == ActionStatus.VERIFIED and log == ["installed 07 answer="]


@needs_sh
def test_refused_on_the_nac(nac, zip_path):
    (nac.root / "fw").write_text("unknown")
    entry, _ = do(nac, "unchained_install", zip_path, ["07"])
    assert entry.status == ActionStatus.FAILED and "firmware" in entry.error
    (nac.root / "fw").write_text("44.1")
    entry, _ = do(nac, "unchained_install", zip_path, ["06"], answers={"06": "3; reboot"})
    assert entry.status == ActionStatus.FAILED and "answers" in entry.error
    custom = nac.root / "Data/mnt-wt/custom"
    (custom / "etc").mkdir(parents=True)
    (custom / "bin").mkdir()
    (custom / "bin/libnac-aanav.so").write_text("")
    (custom / "etc/aanav.conf").write_text("ENABLED=1\n")
    entry, _ = do(nac, "unchained_install", zip_path, ["02"])
    assert "Android Auto turns" in entry.error
    assert not (nac.root / "opt/nac-unchained").exists()


@needs_sh
def test_a_damaged_package_and_a_lost_job(nac, zip_path, release):
    un.read_status(nac, release, nac)
    nac.upload(f"{un.WORK}/package.tgz", b"damaged")
    assert "NU_BAD" in nac.run(f"sh {un.SCRIPT} unpack {'0' * 64}").stdout
    assert "NU_NOPACKAGE" in nac.run(f"sh {un.SCRIPT} start remove 02").stdout
    (nac.root / "work/nac-unchained/pid").write_text("999999\n")  # killed, e.g. by a restart
    (nac.root / "work/nac-unchained/log").write_text("one\n")
    out = nac.run(f"sh {un.SCRIPT} progress 0").stdout
    assert un._progress(out) == [(1, "one"), (0, "@@RC lost")]


# --- our apps are not switched on next to it ----------------------------------------------

@needs_sh
def test_our_app_is_refused_next_to_a_clashing_feature(tmp_path):
    features = tmp_path / "features"
    (features / "06-map/preload").mkdir(parents=True)
    (features / "06-map/preload/oip-pi-androidauto.service").write_text("x")

    class Runner:
        def run(self, command, timeout=10.0):
            command = command.replace("/opt/nac-unchained/features", features.as_posix())
            return CommandResult(command, 0, subprocess.run([SH, "-c", command], capture_output=True).stdout.decode())

    assert "06-map" in un.blocks_our_app(Runner(), "aawifi_settings", {"wireless": True})
    assert un.blocks_our_app(Runner(), "aawifi_settings", {"wireless": False}) == ""
    assert un.blocks_our_app(Runner(), "topswipe_settings", {"enabled": True}) == ""
    (features / "06-map/DISABLED").write_text("")
    assert un.blocks_our_app(Runner(), "aanav_settings", {"enabled": True}) == ""
    (features / "03-full").mkdir()
    (features / "03-full/feature-apply.sh").write_text("")
    assert un.blocks_our_app(Runner(), "aanav_settings", {"enabled": True}) == ""
    assert "03-full" in un.blocks_our_app(Runner(), "aafs_settings", {"fullscreen": True})


@needs_sh
def test_the_nacs_own_check_agrees_with_the_manager(tmp_path):
    """share/<app>/clash (the start scripts and the settings page) against blocks_our_app()."""
    from nac_manager import aafs, aanav, aawifi, remote_files

    features = tmp_path / "features"

    def sh(command):
        command = command.replace("/opt/nac-unchained/features", features.as_posix())
        return subprocess.run([SH, "-c", command], capture_output=True, text=True).stdout.strip()

    class Runner:
        def run(self, command, timeout=10.0):
            return CommandResult(command, 0, sh(command))

    scripts = {"aanav_settings": aanav.CLASH, "aawifi_settings": aawifi.CLASH, "aafs_settings": aafs.CLASH}
    assert scripts.keys() == un.SWITCHES.keys()

    def blocked():
        result = set()
        for action, path in scripts.items():
            text = sh(remote_files.read(path).decode())
            manager = un.blocks_our_app(Runner(), action, {un.SWITCHES[action][1]: True})
            assert bool(text) == bool(manager), (action, text, manager)
            if text:
                assert text.startswith("clashes with NAC UNCHAINED ") and "\n" not in text
                result.add(un.SWITCHES[action][0])
        return result

    assert blocked() == set()  # not installed at all
    (features / "03-full").mkdir(parents=True)
    (features / "03-full/feature-apply.sh").write_text("")
    (features / "07-less").mkdir()
    (features / "07-less/feature-apply.sh").write_text("")
    assert blocked() == {"aafs"}
    (features / "06-map/preload").mkdir(parents=True)
    (features / "06-map/preload/oip-pi-androidauto.service").write_text("x")
    assert blocked() == {"aafs", "aanav", "aawifi"}
    for name in ("03-full", "06-map"):
        (features / name / "DISABLED").write_text("")
    assert blocked() == set()


@needs_sh
@pytest.mark.parametrize("ours, key, refused", [("aafs", "FULLSCREEN", ["02", "03"]), ("aanav", "ENABLED", ["02"])])
@pytest.mark.parametrize("content", [files, packed])
def test_the_script_on_the_nac_refuses_a_clash_itself(nac, tmp_path, content, ours, key, refused):
    """Whoever starts it (the manager checks first; a USB stick wouldn't)."""
    release = un.load_release(make_zip(tmp_path / "v9.zip", content()))
    un.read_status(nac, release, nac)
    custom = nac.root / "Data/mnt-wt/custom"
    (custom / "etc").mkdir(parents=True)
    (custom / "bin").mkdir()
    (custom / f"bin/libnac-{ours}.so").write_text("")
    (custom / f"etc/{ours}.conf").write_text(f"{key}=1\n")
    log: list[str] = []
    result = un.run_job(nac, nac, release, ["install", "44.1", "v9", COMMIT, "02", "03", "07"], ["02", "03", "07"],
                        log.append)
    assert (result.code, result.done, result.failed) == ("1", [], refused)
    assert "Nothing was installed." in log and not (nac.root / "opt/nac-unchained").exists()


def test_the_guard_knows_our_settings():
    import nac_manager.app  # noqa: F401
    from nac_manager.actions.registry import get_action_class
    for action, (_, switch) in un.SWITCHES.items():
        assert switch in {p.name for p in get_action_class(action).params}


# --- downloading ------------------------------------------------------------------------------

def test_download_is_kept_and_must_be_the_commit(tmp_path, monkeypatch):
    monkeypatch.setattr(external, "CACHE", tmp_path / "cache")
    data = make_zip(tmp_path / "remote.zip", files()).read_bytes()
    asked: list[str] = []

    def fake(url, accept="", timeout=0.0):
        asked.append(url)
        if url.endswith("/releases/latest"):
            return io.BytesIO(b'{"tag_name": "v9"}')
        return io.BytesIO(COMMIT.encode() if "/commits/" in url else data)

    monkeypatch.setattr(external, "_open", fake)
    remote = external.newest(un.REPO)
    assert remote == external.Remote("v9", COMMIT)
    path = external.download(un.REPO, remote)
    assert external.kept(un.REPO) == [path] and path.name == "v9.zip"
    count = len(asked)
    assert external.download(un.REPO, remote) == path and len(asked) == count  # not again
    with pytest.raises(ExternalError, match="commit"):
        external.download(un.REPO, external.Remote("v10", OTHER))
    assert external.kept(un.REPO) == [path] and not list(path.parent.glob("*.part"))


# --- the page ------------------------------------------------------------------------------------

@needs_sh
async def test_the_page_installs(nac, tmp_path, monkeypatch):
    from nac_manager.app import NACManager
    from nac_manager.tui.app import NACManagerApp
    from nac_manager.tui.external import AskScreen, ExternalPatches
    from textual.widgets import Button, OptionList, SelectionList, Static, TabbedContent

    monkeypatch.setattr(external, "CACHE", tmp_path / "cache")
    make_zip(tmp_path / "cache/nac_unchained/v9.zip", files())
    monkeypatch.setattr(NACManager, "connected", property(lambda self: True))
    monkeypatch.setattr(NACManager, "channel", property(lambda self: "ssh"))
    cfg = AppConfig()
    cfg.journal.path = str(tmp_path / "j.db")
    app = NACManagerApp(cfg)
    async with app.run_test(size=(140, 50)) as pilot:
        app.query_one(TabbedContent).active = "tasks"
        await pilot.pause()
        listing = app.query_one("#task-list", OptionList)
        listing.highlighted = listing.get_option_index("ext-unchained")
        await settle(pilot, lambda: bool(app.query("#open-external")))
        assert "other people" in str(app.query_one("#task-desc", Static).render())
        app.manager._runner = nac
        app.query_one("#open-external", Button).press()
        await settle(pilot, lambda: isinstance(app.screen, ExternalPatches))
        page = app.screen
        features = page.query_one("#ext-features", SelectionList)
        await settle(pilot, lambda: page._status is not None and not page._busy, 20)
        assert features.option_count == 5 and page.query_one("#ext-install", Button).disabled
        features.select("06")
        await settle(pilot, lambda: not page.query_one("#ext-install", Button).disabled)
        page.query_one("#ext-install", Button).press()
        await settle(pilot, lambda: isinstance(app.screen, AskScreen) and bool(app.screen.query(OptionList)))
        app.screen.query_one(OptionList).highlighted = 1  # "2 = wide"
        app.screen.query_one(OptionList).action_select()
        await settle(pilot, lambda: isinstance(app.screen, AskScreen) and app.screen._answers[0][0] == "yes"
                     and bool(app.screen.query(OptionList)))
        app.screen.query_one(OptionList).highlighted = 0
        app.screen.query_one(OptionList).action_select()
        await settle(pilot, lambda: page._status is not None and "06" in page._status.installed and not page._busy, 30)
        assert "Done" in str(page.query_one("#ext-status", Static).render())
        assert "installed" in str(features.get_option_at_index(3).prompt)
        assert not page.query_one("#ext-update", Button).disabled
        # again: "No answer" keeps the settings and comes first now
        features.select("06")
        await settle(pilot, lambda: not page.query_one("#ext-install", Button).disabled)
        page.query_one("#ext-install", Button).press()
        await settle(pilot, lambda: isinstance(app.screen, AskScreen) and bool(app.screen.query(OptionList)))
        assert [value for value, _ in app.screen._answers] == ["", "1", "2"]
        await pilot.press("escape")
        await settle(pilot, lambda: app.screen is page)
        # removing with an older release than the installed one
        page._status.releases["06"] = ("v10", OTHER)
        page.query_one("#ext-remove", Button).press()
        await settle(pilot, lambda: isinstance(app.screen, AskScreen))
        assert "WARNING: 06 came from a newer release (v10) than v9" in app.screen._message
        await pilot.press("escape")
        await settle(pilot, lambda: app.screen is page)
        app.manager._runner = None
        await pilot.press("escape")
        await settle(pilot, lambda: not isinstance(app.screen, ExternalPatches))
