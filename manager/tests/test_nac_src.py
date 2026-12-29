"""nac/: the committed programs match the manifest, and the manifest matches
the sources (a source change without a rebuild fails here: run
tools/build_nac.py, see nac/BUILD.md)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("build_nac", ROOT / "tools" / "build_nac.py")
build_nac = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(build_nac)

MANIFEST = json.loads((ROOT / "nac" / "manifest.json").read_text(encoding="utf-8"))


def test_sources_were_rebuilt():
    assert build_nac.stale(MANIFEST) == [], "nac/ changed since the last build: run python tools/build_nac.py"


def test_every_test_of_the_makefile_is_in_the_manifest():
    """So a test that never ran (--no-test) can't go unnoticed"""
    makefile = (ROOT / "nac" / "Makefile").read_text(encoding="utf-8")
    tests = re.search(r"^TESTS := (.*)$", makefile, re.M)[1].split()
    assert tests and set(tests) <= set(MANIFEST["checks"])
    assert re.findall(r"^check-(\w+):", makefile, re.M) == tests


def test_committed_programs_match_the_manifest():
    assert set(MANIFEST["programs"]) == set(build_nac.INSTALL)
    for name, info in MANIFEST["programs"].items():
        data = (build_nac.BIN_DIR / name).read_bytes()
        assert hashlib.sha256(data).hexdigest() == info["sha256"], name
        assert len(data) == info["size"]
        assert info["installed_as"] == build_nac.INSTALL[name]


# Dynamically linked on purpose: against the NAC's own libraries (see the Makefile).
DYNAMIC = {"nac-urlpsa", "nac-securetime", "nac-pclblob"}


def test_nac_urlpsa_needs_only_the_nacs_persistence_library():
    data = (build_nac.BIN_DIR / "nac-urlpsa").read_bytes()
    assert b"/lib/ld-linux-armhf.so.3\x00" in data  # the NAC's loader
    assert b"libpersistence_client_library.so.7\x00" in data
    # no libc of its own: the build machine's is far newer than the NAC's 2.18
    assert b"libc.so.6" not in data and b"GLIBC_" not in data


def test_nac_securetime_needs_only_the_nacs_persistence_library():
    data = (build_nac.BIN_DIR / "nac-securetime").read_bytes()
    assert b"/lib/ld-linux-armhf.so.3\x00" in data  # the NAC's loader
    assert b"libpersistence_client_library.so.7\x00" in data
    assert b"libc.so.6" not in data and b"GLIBC_" not in data


def test_nac_pclblob_needs_only_the_nacs_persistence_library():
    data = (build_nac.BIN_DIR / "nac-pclblob").read_bytes()
    assert b"/lib/ld-linux-armhf.so.3\x00" in data  # the NAC's loader
    assert b"libpersistence_client_library.so.7\x00" in data
    assert b"libc.so.6" not in data and b"GLIBC_" not in data


def test_programs_are_static_arm_executables():
    for name in set(MANIFEST["programs"]) - DYNAMIC:
        data = (build_nac.BIN_DIR / name).read_bytes()
        assert data[:4] == b"\x7fELF" and data[4] == 1 and data[5] == 1  # 32-bit, little-endian
        assert int.from_bytes(data[18:20], "little") == 40  # EM_ARM
        # static: no program header asks for a dynamic loader (PT_INTERP = 3)
        phoff = int.from_bytes(data[28:32], "little")
        phentsize = int.from_bytes(data[42:44], "little")
        phnum = int.from_bytes(data[44:46], "little")
        types = [int.from_bytes(data[phoff + i * phentsize:phoff + i * phentsize + 4], "little")
                 for i in range(phnum)]
        assert types and 3 not in types, name


def test_only_what_changed_is_stale(tmp_path, monkeypatch):
    src = tmp_path / "nac_src"
    (src / "apps").mkdir(parents=True)
    for name in ("a.c", "a.h", "b.c", "test_a.py"):
        (src / "apps" / name).write_bytes(name.encode() + b"\n")
    (src / "Makefile").write_bytes(b"all:\n")
    monkeypatch.setattr(build_nac, "SRC", src)
    monkeypatch.setattr(build_nac, "INSTALL", {"a": "/a", "b": "/b"})

    def entry(*names):
        return {"version": "1234567", "sources": {f"apps/{n}": build_nac.file_hash(src / "apps" / n) for n in names}}

    manifest = {"makefile": build_nac.file_hash(src / "Makefile"),
                "programs": {"a": entry("a.c", "a.h"), "b": entry("b.c")}, "checks": {"a-test": entry("a.c", "test_a.py")}}
    assert build_nac.stale(manifest) == []
    (src / "BUILD.md").write_text("docs")
    (src / "apps" / "a.c").write_bytes(b"a.c\r\n")  # a Windows checkout
    assert build_nac.stale(manifest) == []
    (src / "apps" / "a.h").write_bytes(b"new\n")
    assert build_nac.stale(manifest) == ["a: apps/a.h changed"]
    (src / "apps" / "test_a.py").unlink()
    assert build_nac.stale(manifest) == ["a: apps/a.h changed", "a-test: apps/test_a.py changed"]
    (src / "Makefile").write_bytes(b"all: a\n")
    assert build_nac.stale(manifest)[0] == "the Makefile changed"
    monkeypatch.setattr(build_nac, "INSTALL", {"a": "/a"})
    assert "other programs are installed" in build_nac.stale(manifest)


def test_programs_built_from_uncommitted_sources():
    programs = {"a": {"version": "1234567"}, "b": {"version": "1234567-dirty"}, "c": {"version": "unknown"}}
    assert build_nac.built_uncommitted({"programs": programs}) == ["b", "c"]
