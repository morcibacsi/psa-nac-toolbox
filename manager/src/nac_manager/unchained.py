"""NAC UNCHAINED (https://github.com/Omelnyk55/nac_unchained), an add-on set by
other authors: what a release contains, what may be installed, and running its
own installers on the NAC through setup_assets/nac_unchained.sh.
The rules and why: docs/development/EXTERNAL_PATCHES_PLAN.md.
"""

from __future__ import annotations

import hashlib
import io
import re
import tarfile
import time
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nac_manager import external, remote_files
from nac_manager.external import ExternalError
from nac_manager.shell.quoting import shell_quote

NAME = "NAC UNCHAINED"
REPO = "Omelnyk55/nac_unchained"
URL = f"https://github.com/{REPO}"
LICENSE = "PolyForm Noncommercial 1.0.0 (noncommercial use only)"
# The releases this module was checked with: others may work, but nobody looked.
KNOWN = {"df0ece61885b1922ed601d2cccdfe0b84ba8c7e10af9a10cda641c95480160c3": "Nac_Unchained_v1.6",
         "1e07ce80b0bfa5309586822469b3c332721ccfe1be2281fc10adfe65b10831ca": "Nac_Unchained_v2.0",
         "0dbab89d05477b4f193b07cac422ad7b5361a1aa27ecf7ea57c6e06ff85dfa3d": "Nac_Unchained_v2.1",
         "4529d9a379d20d9b103420f7f28a543728776177a803bdb6ef850331106b755b": "Nac_Unchained_v2.2"}

WORK = "/tmp/nac-external/nac-unchained"
SCRIPT = f"{WORK}/nac_unchained.sh"
ASSET = Path(__file__).resolve().parent / "setup_assets" / "nac_unchained.sh"
FRAMEWORK = "_framework"
FEATURE_DIR = re.compile(r"([0-9]{2})_[A-Za-z0-9_]+")
FULLSCREEN = "03"  # does the same as our Full screen
OUR_APPS = {"aanav": "Android Auto turns", "aawifi": "Wireless Android Auto", "aafs": "Android Auto full screen"}
# The setting that switches each of them on, by the action that writes it
SWITCHES = {"aanav_settings": ("aanav", "enabled"), "aawifi_settings": ("aawifi", "wireless"),
            "aafs_settings": ("aafs", "fullscreen")}

POLL = 2.0
JOB_TIMEOUT = 45 * 60.0
SILENCE = 5 * 60.0  # how long the NAC may be out of reach while a job runs


@dataclass(frozen=True)
class Feature:
    number: str
    folder: str
    name: str
    info: str
    firmware: tuple[str, ...]
    alt: str = ""
    ask: str = ""
    answers: tuple[tuple[str, str], ...] = ()  # (value, meaning)
    ask_enter: str = ""  # what no answer means
    hooks: bool = False  # loads a library into the Android Auto service
    size: int = 0
    problem: str = ""  # why this manager can't install it

    @property
    def title(self) -> str:
        return f"{self.number} {self.name}"


@dataclass(frozen=True)
class Release:
    path: Path
    tag: str
    commit: str
    features: dict[str, Feature]
    fw_detect: bytes

    @property
    def known(self) -> bool:
        return self.commit in KNOWN

    def bundle(self, numbers: Iterable[str]) -> bytes:
        """What the NAC needs for these features, as a tar.gz."""
        wanted = {FRAMEWORK, *(self.features[n].folder for n in numbers)}
        out = io.BytesIO()
        with zipfile.ZipFile(self.path) as z, tarfile.open(fileobj=out, mode="w:gz") as tar:
            for info, name in _files(z):
                parts = name.split("/")
                if parts[0] not in wanted or parts[1] == "images":
                    continue
                entry = tarfile.TarInfo(name)
                entry.size, entry.mode, entry.mtime = info.file_size, 0o644, int(time.time())
                with z.open(info) as f:
                    tar.addfile(entry, f)
        return out.getvalue()


@dataclass
class Status:
    installed: dict[str, bool] = field(default_factory=dict)  # number -> on
    releases: dict[str, tuple[str, str]] = field(default_factory=dict)  # number -> (tag, commit)
    ours: list[str] = field(default_factory=list)  # our clashing apps that are on
    firmware: str = ""
    firmware_name: str = ""
    free: int = -1  # bytes for /opt; -1: unknown
    busy: bool = False


# --- the release ---------------------------------------------------------------

def _files(z: zipfile.ZipFile) -> list[tuple[zipfile.ZipInfo, str]]:
    """The regular files, with their paths below the zip's top folder."""
    result = []
    for info in z.infolist():
        if info.is_dir():
            continue
        path = info.filename
        parts = path.split("/")
        if (path.startswith("/") or "\\" in path or ":" in path or any(p in ("", ".", "..") for p in parts)
                or not path.isprintable() or (info.external_attr >> 16) & 0o170000 == 0o120000):
            raise ExternalError(f"The zip has an unusable path: {path[:80]!r}")
        if len(parts) > 2:
            result.append((info, "/".join(parts[1:])))
    return result


def _about(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep and re.fullmatch(r"[A-Z][A-Za-z0-9_]*", key):
            values.setdefault(key, "".join(c for c in value if " " <= c <= "~").strip())
    return values


def _feature(number: str, folder: str, files: dict[str, bytes], size: int) -> Feature:
    about = _about(files.get("about.txt", b"").decode("utf-8", "replace"))
    install = files.get("install.sh", b"")
    problem = ""
    if not about.get("NAME") or not about.get("FIRMWARE"):
        problem = "its about.txt has no name or firmware"
    elif "uninstall.sh" not in files or b"--no-reboot" not in install or b"--no-reboot" not in files["uninstall.sh"]:
        problem = "its installer doesn't work the way this manager knows"
    elif b"fw_confirm" not in install:
        problem = "its installer doesn't check the firmware"
    answers = tuple((a, about.get(f"ASK_{a}", a)) for a in about.get("ASK_ANSWERS", "").split()
                    if re.fullmatch(r"[A-Za-z0-9]{1,20}", a))
    if about.get("ASK") and (not answers or b"NACU_FEATURE_ANSWER" not in install):
        problem = problem or "it asks a question this manager can't pass on"
    scripts = b"\n".join(data for name, data in files.items() if name.startswith("payload/"))
    # Since v2.0 payload/ is packed (pack.bin): the uninstaller, which isn't, names the service too
    hooks = (b"oip-pi-androidauto.service" in files.get("uninstall.sh", b"")
             or (b"oip-pi-androidauto" in scripts and b"preload/" in scripts))
    return Feature(number, folder, about.get("NAME") or folder[3:].replace("_", " "), about.get("INFO", ""),
                   tuple(about.get("FIRMWARE", "").split()), about.get("ALT", ""), about.get("ASK", ""), answers,
                   about.get("ASK_ENTER", ""), hooks, size, problem)


def load_release(path: Path) -> Release:
    """Read a release's zip, without unpacking it. ExternalError: not one we can use."""
    commit = external.zip_commit(path)
    if not commit:
        raise ExternalError(f"{path.name} isn't a source zip from GitHub (it doesn't name its commit)")
    small: dict[str, dict[str, bytes]] = {}
    sizes: dict[str, int] = {}
    with zipfile.ZipFile(path) as z:
        for info, name in _files(z):
            folder, _, inside = name.partition("/")
            if not inside or (folder != FRAMEWORK and not FEATURE_DIR.fullmatch(folder)):
                continue
            sizes[folder] = sizes.get(folder, 0) + info.file_size
            files = small.setdefault(folder, {})
            if inside.endswith(".sh") or inside == "about.txt":
                files[inside] = z.read(info)
                if inside.endswith(".sh") and b"\r" in files[inside]:
                    raise ExternalError(f"{name} has Windows line endings: use the zip as GitHub made it")
    framework = small.get(FRAMEWORK, {})
    detect = framework.get("fw-detect.sh", b"")
    if "install-framework.sh" not in framework or b"fw_detect()" not in detect or b"NACU_FW_OK" not in detect:
        raise ExternalError(f"{path.name} isn't a {NAME} release this manager can use")
    features: dict[str, Feature] = {}
    for folder in sorted(small):
        if folder == FRAMEWORK:
            continue
        number = folder[:2]
        if number in features:
            raise ExternalError(f"{path.name} has two features with the number {number}")
        features[number] = _feature(number, folder, small[folder], sizes[folder])
    if not features:
        raise ExternalError(f"{path.name} has no features")
    tag = KNOWN.get(commit) or (path.stem if external.TAG.fullmatch(path.stem) else commit[:10])
    return Release(path, tag, commit, features, detect)


# --- what may be done ------------------------------------------------------------

def alternatives(release: Release, number: str) -> set[str]:
    f = release.features[number]
    return ({f.alt} if f.alt else set()) | {n for n, other in release.features.items() if other.alt == number}


def version(tag: str) -> tuple[int, ...]:
    """The version in a release's name ("Nac_Unchained_v1.6", "Nac_Unchained_v.1.0"); (): it has none."""
    m = re.search(r"v\.?([0-9]+(?:\.[0-9]+)*)$", tag, re.IGNORECASE)
    numbers = [int(n) for n in m[1].split(".")] if m else []
    while numbers and not numbers[-1]:  # 2.0 is 2
        numbers.pop()
    return tuple(numbers)


def newer_installed(release: Release, status: Status, numbers: Iterable[str]) -> dict[str, str]:
    """Those of *numbers* that are installed from a newer release than this one: number -> its tag.
    An older release doesn't know a newer one's parts and would leave them on the NAC."""
    this = version(release.tag)
    tags = {n: status.releases[n][0] for n in sorted(numbers) if n in status.installed and n in status.releases}
    return {n: tag for n, tag in tags.items() if this and version(tag) > this}


def clash(feature: Feature, ours: Iterable[str]) -> str:
    """Which of our apps that are on *feature* can't run next to."""
    return ", ".join(OUR_APPS[app] for app in ours
                     if feature.hooks or (feature.number == FULLSCREEN and app == "aafs"))


def problems(release: Release, number: str, status: Status) -> list[str]:
    """Why this feature can't be installed on this NAC now."""
    f = release.features[number]
    result = [f.problem] if f.problem else []
    if status.firmware not in f.firmware:
        name = status.firmware if status.firmware not in ("", "unknown") else status.firmware_name or "not recognised"
        result.append(f"not made for this NAC's firmware ({name})")
    for other in sorted(alternatives(release, number) & status.installed.keys()):
        result.append(f"an alternative to {other}, which is installed: remove that first")
    if names := clash(f, status.ours):
        result.append(f"clashes with our {names}: switch it off in Apps & updates first")
    return result


@dataclass
class InstallPlan:
    numbers: list[str] = field(default_factory=list)  # all that will be installed, in order
    added: list[str] = field(default_factory=list)  # not asked for, but from another release
    errors: list[str] = field(default_factory=list)


def plan_install(release: Release, chosen: Iterable[str], status: Status) -> InstallPlan:
    """*chosen*, and every installed feature that isn't from this release."""
    chosen = set(chosen)
    plan = InstallPlan()
    if unknown := chosen - release.features.keys():
        plan.errors.append(f"not in this release: {', '.join(sorted(unknown))}")
        return plan
    stale = {n for n in status.installed if status.releases.get(n, ("", ""))[1] != release.commit}
    if gone := stale - release.features.keys():
        plan.errors.append(f"{', '.join(sorted(gone))} is installed but not in this release: remove it first, "
                           "with the release it came from")
    if newer := newer_installed(release, status, status.installed):
        plan.errors.append(f"{', '.join(newer)} came from a newer release ({', '.join(sorted(set(newer.values())))}) "
                           f"than {release.tag}: remove it first, with the release it came from")
    plan.added = sorted((stale & release.features.keys()) - chosen)
    plan.numbers = sorted(chosen | set(plan.added))
    for n in plan.numbers:
        plan.errors += [f"{release.features[n].title}: {p}" for p in problems(release, n, status)]
        plan.errors += [f"{n} and {other} are alternatives: choose one"
                        for other in sorted(alternatives(release, n) & chosen) if n in chosen and n < other]
    size = 2 * sum(release.features[n].size for n in plan.numbers)  # a copy and the backups
    if 0 <= status.free < size:
        plan.errors.append(f"not enough room on the NAC: {status.free >> 20} MB free, {(size >> 20) + 1} MB needed")
    return plan


# --- on the NAC --------------------------------------------------------------------

def parse_status(output: str) -> Status:
    if "NU_END" not in output:
        raise ExternalError(f"The NAC's answer can't be read: {output.strip()[-200:] or 'nothing'}")
    st = Status()
    for line in output.splitlines():
        key, _, value = line.strip().partition("=")
        words = value.split()
        if key == "NU_FEATURE" and len(words) == 2:
            st.installed[words[0]] = words[1] == "on"
        elif key == "NU_RECORD" and len(words) == 3:
            st.releases[words[0]] = (words[1], words[2])
        elif key == "NU_OURS" and value in OUR_APPS:
            st.ours.append(value)
        elif key == "NU_FREE" and value.isdigit():
            st.free = int(value) * 1024
        elif key == "NU_FW":
            st.firmware = value
        elif key == "NU_FW_NAME":
            st.firmware_name = value
        elif key == "NU_JOB":
            st.busy = True
    st.releases = {n: r for n, r in st.releases.items() if n in st.installed}
    return st


def read_status(runner: Any, release: Release, uploader: Any = None) -> Status:
    """Puts our script and the release's firmware check into WORK, and asks."""
    r = runner.run(f"mkdir -p {WORK}", timeout=10.0)
    if not r.success:
        raise ExternalError(f"{WORK} can't be made on the NAC: {r.stdout}")
    try:
        for name, data in (("nac_unchained.sh", ASSET.read_bytes()), ("fw-detect.sh", release.fw_detect)):
            remote_files.copy(runner, f"{WORK}/{name}", data, "644", uploader=uploader)
    except remote_files.CopyError as e:
        raise ExternalError(str(e)) from e
    return parse_status(runner.run(f"sh {SCRIPT} status", timeout=60.0).stdout)


@dataclass
class JobResult:
    code: str = ""  # "0": all went well; "lost": it was cut off (a restart?)
    done: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)

    def take(self, line: str) -> bool:
        """Take a mark of our script; False: the line is for the user."""
        if not line.startswith("@@"):
            return False
        word, _, value = line[2:].partition(" ")
        if word == "RC":
            self.code = value.strip()
        elif word in ("OK", "FAIL"):
            for numbers in (self.done, self.failed):  # a second try replaces the first
                if value in numbers:
                    numbers.remove(value)
            (self.done if word == "OK" else self.failed).append(value)
        return True


def run_job(runner: Any, uploader: Any, release: Release, args: list[str], numbers: list[str],
            log: Callable[[str], None], status: Callable[[str], None] = lambda text: None) -> JobResult:
    """Send the package, start "nac_unchained.sh start *args*" and follow it to its end."""
    data = release.bundle(numbers)
    status(f"Sending {len(data) / (1 << 20):.1f} MB to the NAC…")
    if uploader is None or not uploader.upload(f"{WORK}/package.tgz", data):
        raise ExternalError("The package could not be sent: this needs a working SSH connection")
    out = runner.run(f"sh {SCRIPT} unpack {hashlib.sha256(data).hexdigest()}", timeout=180.0).stdout
    if "NU_UNPACKED" not in out:
        why = {"NU_BUSY": "another job is still running", "NU_BAD": "it arrived damaged",
               "NU_NOROOM": f"it can't be unpacked, is /tmp full? ({out.strip()[-200:]})"}
        raise ExternalError("The package can't be used on the NAC: " + next(
            (text for mark, text in why.items() if mark in out), out.strip()[-200:] or "no answer"))
    # From here on an answer may get lost while the job runs: ask for its log all the same.
    out = runner.run(f"sh {SCRIPT} start {' '.join(shell_quote(a) for a in args)}", timeout=30.0).stdout
    if any(mark in out for mark in ("NU_BUSY", "NU_NOPACKAGE", "NU_NOSTART")):
        raise ExternalError(f"The job didn't start on the NAC ({out.strip()[-200:]})")

    status("Working on the NAC…")
    result, seen = JobResult(), 0
    begin = heard = time.monotonic()
    while not result.code:
        time.sleep(POLL)
        now = time.monotonic()
        try:
            r = runner.run(f"sh {SCRIPT} progress {seen}; echo NU_READ", timeout=20.0)
            answered = "NU_READ" in r.stdout
        except (OSError, RuntimeError):
            answered = False
        if not answered:
            if now - heard > SILENCE:
                raise ExternalError("The NAC doesn't answer. The job goes on there by itself: connect again "
                                    "and open this page to see what is installed.")
            status("No answer from the NAC, trying again…")
            continue
        heard = now
        for number, line in _progress(r.stdout):
            seen = max(seen, number)
            if not result.take(line):
                log(line)
            elif line.startswith("@@START "):
                f = release.features.get(line.split()[1])
                status(f"Working on {f.title}…" if f else "Working…")
        if not result.code and now - begin > JOB_TIMEOUT:
            raise ExternalError("The job takes unusually long. It goes on on the NAC by itself.")
    return result


def _progress(output: str) -> list[tuple[int, str]]:
    """(line number in the log, text); 0 for the end mark, which isn't in the log."""
    result = []
    for line in output.splitlines():
        number, sep, text = line.partition(":")
        if line.startswith("@@RC "):
            result.append((0, line))
        elif sep and number.isdigit():
            result.append((int(number), text))
    return result


# --- our own apps next to it ---------------------------------------------------------

def guard_command() -> str:
    """Prints NU_ACTIVE=<feature> <file> for what clashes with our Android Auto apps."""
    return ("cd /opt/nac-unchained/features 2>/dev/null && "
            f"for p in */preload/oip-pi-androidauto.service {FULLSCREEN}-*/feature-apply.sh; do "
            '[ -f "$p" ] && [ ! -e "${p%%/*}/DISABLED" ] && echo "NU_ACTIVE=${p%%/*} ${p##*/}"; done; cd /')


def blocks_our_app(runner: Any, action_id: str, params: dict[str, Any]) -> str:
    """Why one of our apps can't be switched on now ("": it can, or it isn't being switched on)."""
    app, switch = SWITCHES.get(action_id, ("", ""))
    if not app or not params.get(switch):
        return ""
    active = set()
    for line in runner.run(f"({guard_command()})", timeout=10.0).stdout.splitlines():
        if line.startswith("NU_ACTIVE="):
            name, _, what = line[len("NU_ACTIVE="):].strip().partition(" ")
            if what == "oip-pi-androidauto.service" or app == "aafs":
                active.add(name)
    return (f"{NAME}'s {', '.join(sorted(active))} is installed and clashes with {OUR_APPS[app]}: "
            "remove it first (Tasks > External patches)") if active else ""
