"""Build nac/ (the programs that run on the NAC) on the Linux build machine.

    python tools/build_nac.py [--all] [--no-test] [--host IP] [--user NAME] [--key PATH]

Sends nac/ to the build machine over SSH. There tools/nac_build_worker.py builds the
programs and runs the unit tests whose sources, commands or compiler changed since
nac/manifest.json was written; the others stay as they are, with the version (git commit)
they were built from. The new programs go to nac/prebuilt/. See nac/BUILD.md.

--all builds and tests everything, and checks that the unchanged programs come out the
same again: for a release.

Settings come from the [build] section of config.toml; arguments override them.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import subprocess
import sys
import tarfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "nac"
BIN_DIR = SRC / "prebuilt"
MANIFEST = SRC / "manifest.json"

sys.path.insert(0, str(SRC))
sys.path.insert(0, str(ROOT / "tools"))
from nac_build_worker import changed_sources, file_hash, uncommitted  # noqa: E402
from nac_payload import CUSTOM, PROGRAMS, assemble  # noqa: E402

INSTALL = {name: f"/{CUSTOM}/bin/{name}" for name in PROGRAMS}

sys.path.insert(0, str(ROOT / "manager" / "src"))


def source_files() -> list[Path]:
    """The files the build uses: C sources, headers, the Makefile and the tests
    it runs (not the docs, the outputs or the manifest)."""
    files = [SRC / "Makefile"]
    for folder in ("apps", "common", "tools"):
        files.extend(p for p in (SRC / folder).rglob("*")
                     if p.is_file() and p.suffix in (".c", ".h", ".py"))
    return sorted(files)


def stale(manifest: dict) -> list[str]:
    """What has to be built or tested again, as far as it can be told without the
    compiler: [] when the programs and the tests are up to date with the sources."""
    found = [] if manifest.get("makefile") == file_hash(SRC / "Makefile") else ["the Makefile changed"]
    if set(manifest["programs"]) != set(INSTALL):
        found.append("other programs are installed")
    for name, entry in {**manifest["programs"], **manifest.get("checks", {})}.items():
        files = changed_sources(entry, SRC) if "sources" in entry else ["everything"]
        if files:
            found.append(f"{name}: {', '.join(files)} changed")
    return found


def built_uncommitted(manifest: dict) -> list[str]:
    """Programs whose version isn't a commit"""
    return [name for name, entry in manifest["programs"].items() if uncommitted(entry["version"])]


def git_version() -> str:
    try:
        return subprocess.run(["git", "describe", "--always", "--dirty"], cwd=ROOT, capture_output=True,
                              text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def source_tar(options: dict) -> bytes:
    files = [(p.relative_to(SRC).as_posix(), p.read_bytes().replace(b"\r\n", b"\n")) for p in source_files()]
    files.append(("nac_build_worker.py", (ROOT / "tools" / "nac_build_worker.py").read_bytes()))
    files.append(("options.json", json.dumps(options).encode()))
    if MANIFEST.is_file():
        files.append(("manifest.json", MANIFEST.read_bytes()))
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in files:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o644
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class BuildMachine:
    def __init__(self, host: str, user: str, key: str, remote_dir: str) -> None:
        from nac_manager.nac_ssh import NacSsh
        self.ssh_exe = NacSsh.find_ssh()
        self.target = f"{user}@{host}"
        self.key = str(Path(key).expanduser())
        self.remote_dir = remote_dir

    def run(self, command: str, input: bytes | None = None, check: bool = True,
            show: bool = False) -> bytes:
        """What the command printed. show: its stderr goes to the screen while it runs."""
        argv = [self.ssh_exe, "-i", self.key, "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
                "-o", "ConnectTimeout=10", self.target, command]
        p = subprocess.run(argv, input=input or b"", stdout=subprocess.PIPE, stderr=None if show else subprocess.PIPE)
        if check and p.returncode != 0 and show:
            raise SystemExit("build machine: failed (above); nothing was changed here")
        if check and p.returncode != 0:
            sys.stderr.write(p.stdout.decode(errors="replace") + (p.stderr or b"").decode(errors="replace"))
            raise SystemExit(f"build machine: command failed ({p.returncode}): {command[:80]}")
        return p.stdout


def main(argv: list[str] | None = None) -> int:
    from nac_manager.config import load_config
    cfg = load_config(ROOT / "manager" / "config.toml").build
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--host", default=cfg.host)
    ap.add_argument("--user", default=cfg.user)
    ap.add_argument("--key", default=cfg.key)
    ap.add_argument("--remote-dir", default=cfg.remote_dir)
    ap.add_argument("--all", action="store_true", help="build and test everything, not only what changed")
    ap.add_argument("--no-test", action="store_true", help="skip the unit tests (they count as not run)")
    args = ap.parse_args(argv)
    if not args.host or not args.user:
        ap.error("set [build] host and user in config.toml, or pass --host and --user")

    vm = BuildMachine(args.host, args.user, args.key, args.remote_dir)
    version = git_version()
    d = args.remote_dir
    print(f"build machine {vm.target}, sources -> ~/{d}, version {version}")

    options = {"version": version, "all": args.all, "test": not args.no_test, "install": list(INSTALL)}
    answer = json.loads(vm.run(f"rm -rf ~/{d} && mkdir -p ~/{d} && tar -xzf - -C ~/{d} && cd ~/{d} && "
                               "python3 nac_build_worker.py", input=source_tar(options), show=True))

    old = json.loads(MANIFEST.read_text(encoding="utf-8")) if MANIFEST.is_file() else {}
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    programs, new = {}, 0
    BIN_DIR.mkdir(parents=True, exist_ok=True)
    for name, installed_as in INSTALL.items():
        before = old.get("programs", {}).get(name, {})
        entry = answer["programs"].get(name)
        if entry is None:
            programs[name] = before
            continue
        data = base64.b64decode(entry.pop("data"))
        if hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise SystemExit(f"{name}: copy didn't arrive intact")
        same = entry["sha256"] == before.get("sha256")
        if not same or not (BIN_DIR / name).is_file() or (BIN_DIR / name).read_bytes() != data:
            (BIN_DIR / name).write_bytes(data)
            new += 1
            print(f"  {name}: {len(data)} bytes, sha256 {entry['sha256'][:16]}...")
        programs[name] = {"sha256": entry.pop("sha256"), "size": entry.pop("size"), "installed_as": installed_as,
                          "version": entry.pop("version"),
                          "built": before["built"] if same and "built" in before else now, **entry}

    # the tests that still exist, in the Makefile's order
    checks = {**old.get("checks", {}), **answer["checks"]}
    manifest = {"makefile": file_hash(SRC / "Makefile"), "compiler": answer["compiler"], "programs": programs,
                "checks": {name: checks[name] for name in answer["names"] if name in checks}}
    MANIFEST.write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8", newline="\n")
    assemble()
    print(f"{len(answer['checks'])} test(s) run and passed, {new} program(s) new in {BIN_DIR.relative_to(ROOT)}")
    if answer["different"]:
        print(f"WARNING: not the same as before although nothing they are built from changed: "
              f"{', '.join(answer['different'])}. nac_build_worker.py misses something they depend on.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
