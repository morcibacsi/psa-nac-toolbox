"""Prepare a FAT32 pen drive for the PC-free NAC setup handoff.

The stable outer format and the takeover rules are in
docs/development/PC_FREE_SETUP.md. The ESP32 only delivers the loader; every
app, updater and setting in this bundle comes from the manager and can be
changed without flashing the ESP32 again. The bundle is applied once, by the
loader; every later update is a normal package for the USB updater.

    python -m nac_manager.setup_usb prepare --dest E:\\ --profile profile.toml

The profile is TOML:

    [settings.topswipe]
    ENABLED = 1
    AXIS = "y"

Only the named keys are written to the NAC; unmentioned settings stay as they
are. The manager's settings modules validate the values and map them to the
app config files under /Data/mnt-wt/custom/etc.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import re
import shutil
import sys
import tarfile
import time
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

from nac_manager import aafs as af
from nac_manager import aatemp as at
from nac_manager import aanav as an
from nac_manager import aawifi as aw
from nac_manager import RELEASE, remote_files, topswipe as ts, usbupdate as uu
from nac_manager.bundle import CATALOG

ENVELOPE = "nac-setup"
FORMAT = "1\n"
FORMAT_LINE = "NAC-SETUP 1\n"
SHA256_NAME = "SHA256"
ARCHIVE_NAME = "setup.tar.gz"

ASSETS = Path(__file__).resolve().parent / "setup_assets"
RUN_SH = ASSETS / "run.sh"
MERGE_AWK = ASSETS / "merge_conf.awk"

# app -> (config path relative to CUSTOM, settings class or None for a tiny
# KEY=0|1 config, allowed keys for the tiny configs). The updater merges these
# before it starts the apps, so nothing has to be restarted for them.
PROFILE_APPS: dict[str, tuple[str, Any, tuple[str, ...]]] = {
    "aafs": ("etc/aafs.conf", af.AafsSettings, ()),
    "aanav": ("etc/aanav.conf", an.AanavSettings, ()),
    "aawifi": ("etc/aawifi.conf", aw.AawifiSettings, ()),
    "aatemp": ("etc/aatemp.conf", at.AatempSettings, ()),
    "appserver": ("etc/appserver.conf", None, ("PHONE", "SYSLOG")),
    "speedlimit": ("etc/speedlimit.conf", None, ("ENABLED", "LOG")),
    "texts": ("etc/texts.conf", None, ("ENABLED",)),
    "topswipe": ("etc/topswipe.conf", ts.TopswipeSettings, ()),
    "updateunlock": ("etc/updateunlock.conf", None, ("ENABLED",)),
}
# Settings that are gone. Setup profiles made before may still have them.
RETIRED = {"aafs": ("HIDE_COLUMNS",), "aanav": ("CLUSTER", "QUIET_NAV")}


class SetupError(ValueError):
    """A profile or setup bundle cannot be made safely."""


@dataclass(frozen=True)
class PreparedUSB:
    drive: Path
    envelope: Path
    sha256: str
    version: int
    apps: tuple[str, ...]
    profile_files: tuple[str, ...]


def default_version() -> int:
    """The release this manager came with, else 0. The updater refuses a release
    with a lower number than an installed app's, so this must never be higher
    than the next release's (a time stamp would block them all)."""
    return int(RELEASE) if re.fullmatch(r"[0-9]+", RELEASE) else 0


def _toggle(app: str, key: str, value: Any) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int) and value in (0, 1):
        return value
    if isinstance(value, str) and value.strip() in ("0", "1"):
        return int(value.strip())
    raise SetupError(f"settings.{app}.{key}: expected 0, 1 or a boolean")


def _coerce(current: int | str, value: Any, where: str) -> int | str:
    if isinstance(current, int):
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, int):
            return value
        if isinstance(value, str) and re.fullmatch(r"-?[0-9]+", value.strip()):
            return int(value.strip())
        raise SetupError(f"{where}: expected a whole number or boolean")
    if isinstance(current, str):
        if isinstance(value, str):
            return value
        raise SetupError(f"{where}: expected text")
    raise SetupError(f"{where}: unsupported setting type")


def _render_app_patch(app: str, values: Mapping[str, Any]) -> bytes:
    """Validate *values* with the app's own settings class and return ONLY the
    selected KEY=value lines. Comments and unselected keys are left for the
    NAC-side merger to preserve."""
    if app not in PROFILE_APPS:
        raise SetupError(f"settings.{app}: no settings profile for this app")
    _rel, cls, manual_keys = PROFILE_APPS[app]
    if not isinstance(values, Mapping):
        raise SetupError(f"settings.{app}: expected a TOML table")

    if cls is None:
        lines = []
        for given, raw in values.items():
            key = str(given).upper()
            if key not in manual_keys:
                raise SetupError(f"settings.{app}.{given}: unknown setting (known: {', '.join(manual_keys)})")
            lines.append(f"{key}={_toggle(app, key, raw)}")
        return ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")

    obj = cls()
    chosen: set[str] = set()
    for given, raw in values.items():
        key = str(given).upper()
        if key in RETIRED.get(app, ()):
            continue
        if key not in {f.name for f in fields(obj)}:
            known = ", ".join(f.name for f in fields(obj))
            raise SetupError(f"settings.{app}.{given}: unknown setting (known: {known})")
        if key in chosen:
            raise SetupError(f"settings.{app}.{given}: setting given twice in different case")
        chosen.add(key)
        where = f"settings.{app}.{key}"
        if key == "MAP" and app == "aanav":
            if isinstance(raw, (list, tuple)):
                if not all(isinstance(item, str) for item in raw):
                    raise SetupError(f"{where}: expected a list of 'from>to' strings")
                text = " ".join(raw)
            elif isinstance(raw, str):
                text = raw
            else:
                raise SetupError(f"{where}: expected text or a list of 'from>to' strings")
            try:
                setattr(obj, key, an.map_from_text(text))
            except ValueError as exc:
                raise SetupError(f"{where}: {exc}") from exc
        else:
            current = getattr(obj, key)
            setattr(obj, key, _coerce(current, raw, where))
    errors = obj.errors()
    if errors:
        detail = "; ".join(f"{key}: {problem}" for key, problem in errors.items())
        raise SetupError(f"settings.{app}: {detail}")

    lines = []
    for field in fields(obj):
        name = field.name
        if name not in chosen:
            continue
        value = getattr(obj, name)
        if name == "MAP" and app == "aanav":
            if value:
                lines.extend(f"MAP={source}>{target}" for source, target in value)
            else:
                lines.append("MAP=")
        else:
            lines.append(f"{name}={value}")
    return ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")


def parse_profile_text(text: str) -> dict[str, dict[str, Any]]:
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise SetupError(f"profile: invalid TOML: {exc}") from exc
    unknown = sorted(set(raw) - {"settings"})
    if unknown:
        raise SetupError(f"profile: unknown top-level key(s): {', '.join(unknown)} (expected [settings.<app>])")
    settings = raw.get("settings", {})
    if not isinstance(settings, Mapping):
        raise SetupError("profile: [settings] must be a table of apps")
    out: dict[str, dict[str, Any]] = {}
    for given_app, values in settings.items():
        app = str(given_app).lower()
        if app not in PROFILE_APPS:
            raise SetupError(f"profile: settings.{given_app}: known apps: {', '.join(PROFILE_APPS)}")
        if not isinstance(values, Mapping):
            raise SetupError(f"profile: settings.{given_app}: expected a table of settings")
        # Render once now so malformed profile files are rejected before writing
        # anything to a drive, even if the caller uses the mapping directly.
        _render_app_patch(app, values)
        out[app] = {str(k).upper(): v for k, v in values.items()}
    return out


def load_profile(path: str | Path | None) -> dict[str, dict[str, Any]]:
    if path is None:
        return {}
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise SetupError(f"profile: cannot read {path}: {exc}") from exc
    return parse_profile_text(text)


def render_profile(profile: Mapping[str, Mapping[str, Any]]) -> dict[str, bytes]:
    """CUSTOM-relative config path -> selected KEY=value lines."""
    out: dict[str, bytes] = {}
    for app in sorted(profile):
        if app not in PROFILE_APPS:
            raise SetupError(f"profile: settings.{app}: known apps: {', '.join(PROFILE_APPS)}")
        rel = PROFILE_APPS[app][0]
        out[rel] = _render_app_patch(app, profile[app])
    return out


def resolve_apps(apps: Iterable[str] | None) -> tuple[str, ...]:
    """The selected apps plus their declared dependencies, without usbupdate.

    None selects every app in the catalog. The updater is always in the bundle
    separately and is not a normal app package in this format.
    """
    available = [app for app in uu.APPS if app != uu.ME]
    if apps is None:
        selected = set(available)
    else:
        requested = list(apps)
        names = [part.strip().lower() for part in requested if part.strip()]
        if not names:
            return ()
        unknown = sorted(set(names) - set(available))
        if unknown:
            raise SetupError(f"unknown app(s): {', '.join(unknown)} (known: {', '.join(available)})")
        selected = set()
        todo = list(names)
        while todo:
            app = todo.pop()
            if app in selected:
                continue
            selected.add(app)
            todo.extend(CATALOG.get(app, {}).get("requires", []))
    return tuple(app for app in uu.APPS if app in selected and app != uu.ME)


def _package_bytes(app: str, version: int, stamp: int) -> bytes:
    entries: list[tuple[str, bytes, int]] = [
        ("APP", f"{app}\n".encode(), 0o644),
        ("VERSION", f"{version}\n".encode(), 0o644),
    ]
    for rel in uu.APPS[app]:
        data = remote_files.read(f"{uu.CUSTOM}/{rel}")
        mode = 0o644 if rel.startswith(("etc/", "share/")) else 0o755
        entries.append((rel, data, mode))
    return archive_bytes(entries, stamp)


def archive_bytes(entries: Iterable[tuple[str, bytes, int]], mtime: int) -> bytes:
    """Deterministic USTAR gzip, the same envelope as tools/make_usb_update.py."""
    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name, data, mode in entries:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = mode
            info.mtime = mtime
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            tar.addfile(info, io.BytesIO(data))
    out = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=out, mtime=mtime, compresslevel=9) as gz:
        gz.write(tar_buf.getvalue())
    return out.getvalue()


def build_setup_bundle(
    apps: Iterable[str] | None = None,
    version: int | None = None,
    profile: Mapping[str, Mapping[str, Any]] | None = None,
    mtime: float | None = None,
) -> tuple[bytes, tuple[str, ...], tuple[str, ...]]:
    """Return (setup.tar.gz bytes, selected app names, profile paths)."""
    profile = dict(profile or {})
    selected = resolve_apps(apps)
    missing_profiles = sorted(set(profile) - set(selected))
    if missing_profiles:
        raise SetupError("profile names unselected app(s): " + ", ".join(missing_profiles))
    stamp = int(time.time() if mtime is None else mtime)
    bundle_version = default_version() if version is None else int(version)
    if bundle_version < 0:
        raise SetupError("version must be a non-negative whole number")
    profile_files = render_profile(profile)

    entries: list[tuple[str, bytes, int]] = []
    def add(name: str, data: bytes, mode: int = 0o644) -> None:
        entries.append((name, data, mode))

    add("FORMAT", FORMAT_LINE.encode())
    add("VERSION", f"{bundle_version}\n".encode())
    add("run.sh", RUN_SH.read_bytes(), 0o755)
    add("updater.sh", remote_files.read(f"{uu.CUSTOM}/start.d/40-usbupdate.sh"), 0o755)
    add("merge_conf.awk", MERGE_AWK.read_bytes(), 0o644)
    add("boot/start.sh", remote_files.read(f"{uu.CUSTOM}/start.sh"), 0o755)
    add("boot/nac-custom.service", remote_files.read("/etc/systemd/system/nac-custom.service"), 0o644)
    for app in selected:
        add(f"nac-update-{app}-{bundle_version}.tar.gz",
            _package_bytes(app, bundle_version, stamp), 0o644)
    if profile_files:
        add("profile/FILES", "".join(f"{rel}\n" for rel in sorted(profile_files)).encode(), 0o644)
        for rel in sorted(profile_files):
            add(f"profile/{rel}", profile_files[rel], 0o644)
    return archive_bytes(entries, stamp), selected, tuple(sorted(profile_files))


def prepare_usb(
    destination: str | Path,
    *,
    apps: Iterable[str] | None = None,
    version: int | None = None,
    profile: Mapping[str, Mapping[str, Any]] | None = None,
    mtime: float | None = None,
    force: bool = False,
) -> PreparedUSB:
    """Build and write `<destination>/nac-setup/` atomically.

    Raises SetupError/OSError without leaving a half-written envelope in its
    final name. An existing envelope is only replaced with force=True; it is
    kept as nac-setup.old while the new one is renamed into place. What an
    interrupted earlier run left behind (our own .nac-setup.tmp, and with force
    nac-setup.old) is deleted first.
    """
    drive = Path(destination)
    if drive.exists() and not drive.is_dir():
        raise SetupError(f"destination is not a folder: {drive}")
    drive.mkdir(parents=True, exist_ok=True)
    bundle_version = default_version() if version is None else int(version)
    data, selected, profile_paths = build_setup_bundle(apps, bundle_version, profile, mtime)
    digest = hashlib.sha256(data).hexdigest()
    final = drive / ENVELOPE
    stage = drive / f".{ENVELOPE}.tmp"
    old = drive / f"{ENVELOPE}.old"
    if final.exists() and not force:
        raise SetupError(f"{final} already exists; use force=True/--force to replace it")
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir()
    try:
        (stage / "FORMAT").write_bytes(FORMAT.encode("ascii"))
        (stage / SHA256_NAME).write_bytes((digest + "\n").encode("ascii"))
        (stage / ARCHIVE_NAME).write_bytes(data)
        if final.exists():
            if old.exists():
                shutil.rmtree(old)
            final.rename(old)
            try:
                stage.rename(final)
            except OSError:
                old.rename(final)
                raise
            # The new envelope is complete now. A failure to remove the backup
            # is not a reason to claim the drive was not prepared.
            shutil.rmtree(old, ignore_errors=True)
        else:
            stage.rename(final)
    except Exception:
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)
        raise
    return PreparedUSB(drive, final, digest, bundle_version, selected, profile_paths)


def _summarize(result: PreparedUSB) -> str:
    lines = [
        f"Prepared {result.envelope}",
        f"  SHA-256: {result.sha256}",
        f"  package version: {result.version}",
        f"  apps: {', '.join(result.apps) if result.apps else '(none)'}",
        f"  settings files: {', '.join(result.profile_files) if result.profile_files else '(none)'}",
        "Remove the drive safely. For the first install: plug in the ESP32 until its LED confirms, "
        "remove it, then plug in this FAT32 drive.",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="nac-setup-usb", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    prep = sub.add_parser("prepare", help="write the nac-setup envelope to a mounted FAT32 drive")
    prep.add_argument("--dest", required=True, type=Path, help="drive/folder to write nac-setup/ into")
    prep.add_argument("--profile", type=Path, help="TOML file with [settings.<app>] tables")
    prep.add_argument("--apps", help="comma-separated app IDs; default every app; 'none' for none")
    prep.add_argument("--version", type=int, help="package version stamped on the apps (default: this manager's release, else 0)")
    prep.add_argument("--force", action="store_true", help="replace an existing nac-setup/ envelope")
    args = ap.parse_args(argv)
    try:
        profile = load_profile(args.profile)
        if args.apps is None:
            apps: Iterable[str] | None = None
        elif args.apps.strip().lower() == "none":
            apps = ()
        else:
            apps = [part for part in args.apps.split(",") if part.strip()]
        result = prepare_usb(
            args.dest,
            apps=apps,
            version=args.version,
            profile=profile,
            force=args.force,
        )
    except (OSError, SetupError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(_summarize(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
