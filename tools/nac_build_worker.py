"""The part of tools/build_nac.py that runs on the build machine.

build_nac.py sends it there with the sources, nac/manifest.json and options.json, and
reads its answer (JSON on stdout; what it is doing goes to stderr). It builds the programs
and runs the tests whose inputs are no longer those in the manifest:

- the sources: the list comes from the compiler (DEPENDENCIES_OUTPUT), not from the
  Makefile, so a header can't be forgotten; plus the Python files the commands name,
- the commands make runs for it (make -n), so a change of the Makefile for one program
  doesn't rebuild the others,
- the toolchain.

Every target is built in a folder of its own (OUT), so they can be built side by side and
the compiler's list is complete for each. build_nac.py imports the first functions too.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import posixpath
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def file_hash(path: Path) -> str:
    """Without the difference between CRLF and LF: Windows checkouts may have either."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:16]


def changed_sources(entry: dict, root: Path) -> list[str]:
    """The sources of a program or test that aren't as when it was built or passed."""
    return [name for name, digest in entry["sources"].items()
            if not (root / name).is_file() or file_hash(root / name) != digest]


def uncommitted(version: str) -> bool:
    return version == "unknown" or version.endswith("-dirty")


# --- on the build machine ------------------------------------------------------------

ROOT = Path(".")
VERSION = "@VERSION@"  # in the commands that are compared: a new commit alone changes nothing


def say(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def output(*argv: str) -> str:
    return subprocess.run(argv, capture_output=True, text=True, check=True).stdout


def toolchains() -> dict[str, str]:
    """For the NAC's programs (the static C library is part of them) and for the tests."""
    cross = "arm-linux-gnueabihf-"
    libc = Path(output(cross + "gcc", "-print-file-name=libc.a").strip())
    arm = output(cross + "gcc", "--version") + output(cross + "ld", "--version") + \
        hashlib.sha256(libc.read_bytes()).hexdigest()
    return {"program": hashlib.sha256(arm.encode()).hexdigest()[:16],
            "check": hashlib.sha256(output("gcc", "--version").encode()).hexdigest()[:16]}


class Target:
    """A program ("program") or a test ("check"): the name in the manifest and make's goal."""

    def __init__(self, kind: str, name: str) -> None:
        self.kind, self.name = kind, name
        self.out = f"build/{name}"
        self.goal = f"{self.out}/{name}" if kind == "program" else f"check-{name}"
        self.commands = output("make", "-n", "-B", *self.args(VERSION))
        self.version = ""
        self.expected = ""  # the hash an unchanged program must have again (--all)

    def args(self, version: str) -> list[str]:
        return [f"OUT={self.out}", f"VERSION={version}", self.goal]

    def why(self, entry: dict | None, toolchain: str, version: str) -> str:
        """Why it has to be built or tested, "" when it doesn't."""
        if not entry or "sources" not in entry:
            return "new"
        files = changed_sources(entry, ROOT)
        if files:
            return ", ".join(posixpath.basename(f) for f in files[:3]) + (" ..." if len(files) > 3 else "") + " changed"
        if entry["commands"] != self.commands_hash():
            return "its commands in the Makefile changed"
        if entry["toolchain"] != toolchain:
            return "other compiler"
        if uncommitted(entry.get("version", "")) and not uncommitted(version):
            return "was built from sources that weren't committed"
        return ""

    def commands_hash(self) -> str:
        return hashlib.sha256(self.commands.encode()).hexdigest()[:16]

    def make(self, *extra: str) -> subprocess.CompletedProcess:
        env = dict(os.environ, DEPENDENCIES_OUTPUT=f"{self.out}.deps")
        return subprocess.run(["make", "-j4", *self.args(self.version), *extra], env=env, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def build(self) -> subprocess.CompletedProcess:
        return self.make("RUN=:")

    def sources(self) -> dict[str, str]:
        named = {posixpath.normpath(f) for f in re.findall(r"[\w./+-]+\.(?:c|py)(?![\w.])", self.commands)}
        rules = Path(f"{self.out}.deps").read_text().replace("\\\n", " ").splitlines()
        used = {posixpath.normpath(f) for rule in rules for f in rule.partition(":")[2].split()}
        missing = {f for f in named if f.endswith(".c")} - used
        if missing:
            raise SystemExit(f"{self.name}: the compiler didn't list {', '.join(sorted(missing))}")
        return {f: file_hash(ROOT / f) for f in sorted(named | used) if not f.startswith("/")}


def run_all(what: str, jobs: list, call, workers: int) -> list:
    """Side by side; what fails is tried again alone. Returns those that failed then too."""
    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(call, jobs))
    failed = []
    for job, result in zip(jobs, results):
        if result.returncode == 0:
            if "once more alone" in (result.stdout or ""):  # test_appserver.py tries its own again
                say(f"{job.name}: passed, but only at the second try:\n{result.stdout}")
            continue
        say(f"{job.name}: {what} failed, once more alone")
        again = call(job)
        if again.returncode != 0:
            say(again.stdout)
            failed.append(job)
        else:
            say(f"{result.stdout}\n{job.name}: OK alone, failed only next to the others (above)")
    return failed


def main() -> int:
    options = json.loads(Path("options.json").read_text())
    version, everything = options["version"], options["all"]
    manifest = json.loads(Path("manifest.json").read_text()) if Path("manifest.json").is_file() else {}
    before = {"program": manifest.get("programs", {}), "check": manifest.get("checks", {})}
    names = {line.split()[0]: line.split()[1:] for line in output("make", "-s", "list").splitlines()}
    missing = set(options["install"]) - set(names["programs"])
    if missing:
        raise SystemExit(f"not in the Makefile's PROGRAMS: {', '.join(sorted(missing))}")
    # A program that isn't installed is only compiled: it counts as a test
    wanted = [("program", n) for n in names["programs"]] + [("check", n) for n in names["checks"]]
    with ThreadPoolExecutor(8) as pool:
        targets = list(pool.map(lambda t: Target(*t), wanted))
    tools = toolchains()

    todo = []
    for t in targets:
        installed = t.name in options["install"]
        entry = before["program" if installed else "check"].get(t.name)
        if not installed and not options["test"]:
            continue
        why = t.why(entry, tools[t.kind], version)
        if not why and not everything:
            continue
        t.version = version
        if not why and installed:  # --all: the same sources must give the same program
            t.version, t.expected = entry["version"], entry["sha256"]
        todo.append(t)
        say(f"  {'build' if t.kind == 'program' else 'test'} {t.name}: {why or '--all'}")
    if len(todo) < len(targets):
        say(f"  unchanged: {len(targets) - len(todo)} of {len(targets)}")

    Path("build").mkdir(exist_ok=True)
    cores = os.cpu_count() or 2
    failed = run_all("build", todo, Target.build, cores)
    if failed:
        raise SystemExit(f"{len(failed)} not built: {', '.join(t.name for t in failed)}")
    checks = [t for t in todo if t.kind == "check"]
    failed = run_all("test", checks, Target.make, cores)
    if failed:
        raise SystemExit(f"{len(failed)} test(s) failed: {', '.join(t.name for t in failed)}")

    answer = {"compiler": output("arm-linux-gnueabihf-gcc", "--version").splitlines()[0],
              "names": [t.name for t in targets], "programs": {}, "checks": {}, "different": []}
    for t in todo:
        entry = {"toolchain": tools[t.kind], "commands": t.commands_hash(), "sources": t.sources()}
        if t.name in options["install"]:
            data = Path(t.goal).read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            if t.expected and t.expected != digest:
                answer["different"].append(t.name)
            answer["programs"][t.name] = {"sha256": digest, "size": len(data), "version": t.version, **entry,
                                          "data": base64.b64encode(data).decode()}
        else:
            answer["checks"][t.name] = entry
    json.dump(answer, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
