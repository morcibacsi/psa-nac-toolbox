"""tools/emulator_signals.py: copying a firmware unpacked on Windows, and judging its frames."""

import importlib.util
import io
import tarfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

spec = importlib.util.spec_from_file_location("emulator_signals", REPO / "tools" / "emulator_signals.py")
es = importlib.util.module_from_spec(spec)
spec.loader.exec_module(es)


def answer(change=lambda name, said, frames: (said, frames)) -> str:
    """The script's output, right unless changed"""
    out = ""
    for name, _, frames in es.STEPS:
        said, got = change(name, "nac-clustertest: ... -> setSignals ACCEPTED", frames or [])
        out += "\n".join([f"## {said}", *got]) + "\n"
    return out


@pytest.fixture
def firmware(tmp_path):
    def put(name: str, data: bytes) -> None:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    put("lib/libc-2.18.so", b"\x7fELF" + bytes(300))
    put("lib/libc.so.6", b"libc-2.18.so")
    put("bin/busybox", b"\x7fELF" + bytes(300))
    put("bin/sh", b"busybox")
    put("usr/bin/env", b"/bin/busybox")
    put("usr/lib/libc.so", b"../../lib/libc.so.6")
    put("etc/resolv.conf", b"/var/run/resolv.conf")
    put("etc/init.sh", b"#!/bin/sh\n")
    put("etc/machine-id", b"00112233445566778899aabbccddeeff")
    put("etc/note", b"busybox and more\n")
    put("etc/os-release", b'VERSION_ID="NAC_SOC_SYS_44.07.05.22_NAC"\n')
    return tmp_path


def test_a_copy_gets_its_links_and_permissions_back(firmware):
    out = io.BytesIO()
    es.pack(firmware, out)
    out.seek(0)
    with tarfile.open(fileobj=out) as tar:
        there = {m.name: m for m in tar}
    links = {name: m.linkname for name, m in there.items() if m.issym()}
    assert links == {
        "lib/libc.so.6": "libc-2.18.so",
        "bin/sh": "busybox",
        "usr/bin/env": "../../bin/busybox",  # not the machine's own /bin
        "usr/lib/libc.so": "../../lib/libc.so.6",
        "etc/resolv.conf": "/var/run/resolv.conf",  # exists only on a running NAC
    }
    assert {name for name, m in there.items() if m.isfile() and m.mode & 0o111} == {
        "lib/libc-2.18.so", "bin/busybox", "etc/init.sh"}
    assert there["etc/machine-id"].isfile() and there["etc/note"].size == 17
    assert all(there[name].isdir() for name in ("dev", "proc", "run", "tmp", "usr/bin"))


def test_the_version_comes_from_the_firmware(firmware):
    assert es.firmware_version(firmware) == "44.07.05.22"
    (firmware / "etc/os-release").unlink()
    with pytest.raises(SystemExit):
        es.firmware_version(firmware)


def test_every_firmware_of_the_app_has_its_numbers():
    maps = es.signal_map(es.SIGMAP.read_text(encoding="utf-8"))
    assert len(maps) == 8
    assert maps["42.01.72.32"] == (0, 0)
    assert maps["44.02.13.12"] == (1, 14)
    assert maps["44.07.33.32"] == (1, 15)
    text = es.script(*maps["44.07.33.32"])
    assert "--sig 155=32" in text and "--offset 16 " in text


def test_the_right_frames_pass():
    assert es.check(answer()) == []


def test_the_new_signal_of_44_07_is_left_out():
    def extra(name, said, frames):
        return said, [f.replace("0000ffff0000", "0002ffff0000") if f.startswith("1e9") else f for f in frames]
    assert "0002ffff0000" in answer(extra)
    assert es.check(answer(extra)) == []


def test_other_frames_a_refusal_and_silence_fail():
    def one(which, said_now=None, frames_now=None):
        return es.check(answer(lambda name, said, frames: (
            said_now or said, frames if frames_now is None else frames_now) if name == which else (said, frames)))
    assert "limit 50" in one("limit 50", frames_now=["1e9 32ff0000ffff0000"])[0]
    assert "no frame" in one("media", frames_now=[])[0]
    assert "not supported" in one("lanes", said_now="setSignals FAILED: not supported")[0]
    media = next(frames for name, _, frames in es.STEPS if name == "media")
    assert "shows nothing" in one(es.WRONG, frames_now=media)[0]
    assert es.check("SensorFramework didn't start:\n") == ["SensorFramework didn't start:"]
    assert es.check("") == ["no answer"]
