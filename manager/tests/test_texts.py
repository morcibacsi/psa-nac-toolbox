"""Texts (nac/apps/texts/, docs/guides/TEXTS.md): the language files, the changes, start.d/48-texts.sh
(run for real in a local sh with fake mounts), the actions and the editor."""

from __future__ import annotations

import hashlib
import io
import re
import shutil
import struct
import subprocess
import tarfile
import time
from pathlib import Path

import pytest

from nac_manager import qm
from nac_manager import remote_files as rf
from nac_manager import texts as tx
from nac_manager import usbupdate as uu
from nac_manager.models import ActionStatus, CommandResult, JournalEntry
from tests.conftest import settle

SH = shutil.which("sh")
needs_sh = pytest.mark.skipif(not SH or not shutil.which("sha256sum"), reason="no POSIX tools")

SCENT = [("CLIMATE_2257", f"climate_{2116 + n}_RadioButton_FRAGRANCE_{n}") for n in (1, 2, 3)]
ENGLISH = {
    SCENT[0]: "Harmony wood", SCENT[1]: "Cosmic cuir", SCENT[2]: "Aerodrive",
    ("MULTIDRIVE_0009", "climate_2193_RadioButton_Multidrive_Fragrance_1"): "Harmony wood",
    ("HMI_0001", "hmi_1_Button_Yes"): "Yes", ("PHONE_0001", "phone_1_Button_Yes"): "Yes",
    ("DRIVE_0001", "drive_1_Label_YES"): "YES",
    ("NAVIGATION_0001", "navigation_1_Label_Left"): "%1 of %2 left",
    ("NAVIGATION_0002", "navigation_2_Label_Two"): "First line\nSecond line",
    ("NAVIGATION_0003", "navigation_3_Label_Empty"): "",
}
HUNGARIAN = {**ENGLISH, ("HMI_0001", "hmi_1_Button_Yes"): "Igen", ("PHONE_0001", "phone_1_Button_Yes"): "Igen",
             SCENT[0]: "Harmónia fa"}


def make_qm(texts: dict[tuple[str, str], str], extra: bytes = b"") -> bytes:
    """A language file as the NAC has them, written independently of qm.py."""
    body, table = b"", []
    for (context, source), text in texts.items():
        src = source.encode()
        h = 0
        for c in src:
            h = (h << 4) + c
            g = h & 0xF0000000
            h = (h ^ (g >> 24)) & ~g & 0xFFFFFFFF
        table.append((h or 1, len(body)))
        for tag, value in ((3, text.encode("utf-16-be")), (8, b""), (6, src), (7, context.encode())):
            body += bytes([tag]) + struct.pack(">I", len(value)) + value
        body += b"\x01"
    hashes = b"".join(struct.pack(">II", *t) for t in sorted(table))
    out = bytes.fromhex("3cb86418caef9c95cd211cbf60a1bddd")
    for tag, data in ((0x42, hashes), (0x69, body)):
        out += struct.pack(">BI", tag, len(data)) + data
    return out + extra


EN, HU = make_qm(ENGLISH, b"\x88\x00\x00\x00\x02\x01\x01"), make_qm(HUNGARIAN)
ORIGINALS = {"en-EN": EN, "hu-HU": HU}


# --- the language file ------------------------------------------------------------------------

def test_a_file_is_read_and_changed():
    f = qm.QmFile(EN)
    assert len(f.entries) == len(ENGLISH) and f.keys[(*SCENT[0], "")] == "Harmony wood"
    data = f.build({(*SCENT[0], ""): "Kívánok! :)"})
    # the same as writing the file with that text in the first place: offsets, hash table, last section
    assert data == make_qm({**ENGLISH, SCENT[0]: "Kívánok! :)"}, b"\x88\x00\x00\x00\x02\x01\x01")
    assert f.build({}) == EN


def test_a_file_it_does_not_fully_know_is_refused():
    for bad in (b"", b"text", EN[:-3], EN[:200], EN[:16], EN + b"\x01"):
        with pytest.raises(qm.QmError):
            qm.QmFile(bad)
    swapped = bytearray(EN)
    swapped[21:29], swapped[29:37] = EN[29:37], EN[21:29]  # the hash table out of order
    with pytest.raises(qm.QmError, match="rebuilt"):
        qm.QmFile(bytes(swapped))
    with pytest.raises(qm.QmError, match="no such text"):
        qm.QmFile(EN).build({("A", "b", ""): "x"})


# --- the changes ----------------------------------------------------------------------------------

def shown(built: tx.TextSet, lang: str, key: tuple[str, str]) -> str:
    return qm.QmFile(built.files.get(lang, ORIGINALS[lang])).keys[(*key, "")]


def test_a_change_in_one_language_and_in_all():
    yes, phone, wood = ("HMI_0001", "hmi_1_Button_Yes"), ("PHONE_0001", "phone_1_Button_Yes"), SCENT[0]
    built = tx.build_set([tx.Rule("en-EN", "Yes", "Sure"), tx.Rule("en-EN", "Harmony wood", "Pine", True)], ORIGINALS)
    assert shown(built, "en-EN", yes) == shown(built, "en-EN", phone) == "Sure"
    assert shown(built, "en-EN", ("DRIVE_0001", "drive_1_Label_YES")) == "YES"  # another text
    assert shown(built, "hu-HU", yes) == "Igen"
    # all languages: the same places, also where that language has another text
    assert shown(built, "hu-HU", wood) == shown(built, "en-EN", wood) == "Pine"
    assert built.changed == 6 and not built.unused
    assert tx.needed_languages([tx.Rule("en-EN", "Yes", "x")], ORIGINALS) == ["en-EN"]
    assert tx.needed_languages([tx.Rule("en-EN", "Yes", "x", True)], ORIGINALS) == ["en-EN", "hu-HU"]


def test_the_more_exact_change_wins():
    yes, phone = ("HMI_0001", "hmi_1_Button_Yes"), ("PHONE_0001", "phone_1_Button_Yes")
    rules = [tx.Rule("hu-HU", "Igen", "Persze"),
             tx.Rule("en-EN", "Yes", "Call", only=((*phone, ""),)),
             tx.Rule("en-EN", "Yes", "OK", True)]
    built = tx.build_set(rules, ORIGINALS)
    assert (shown(built, "en-EN", yes), shown(built, "en-EN", phone)) == ("OK", "Call")
    assert shown(built, "hu-HU", yes) == "Persze"


def test_a_text_that_is_gone_is_reported_and_nothing_else_changes():
    built = tx.build_set([tx.Rule("en-EN", "Old name", "x"), tx.Rule("de-DE", "Ja", "Jo"),
                          tx.Rule("en-EN", "Yes", "Yes")], ORIGINALS)
    assert [r.find for r in built.unused] == ["Old name", "Ja"]
    assert built.files == {} and tx.load_rules(built.rules)[0].find == "Old name"  # kept for another firmware


def test_rules_are_kept_as_json():
    rules = [tx.Rule("en-EN", "First line\nSecond line", "Első\nMásodik", True),
             tx.Rule("en-EN", "Yes", "Igen", only=(("HMI_0001", "hmi_1_Button_Yes", ""),))]
    data = tx.dump_rules(rules)
    assert tx.load_rules(data) == rules and "Második".encode() in data and b"\r" not in data
    again = tx.put_rule(rules, tx.Rule("en-EN", "First line\nSecond line", "New"))
    assert len(again) == 2 and again[-1].text == "New"
    # one change per text: another choice of places takes the place of the first
    assert tx.put_rule(rules, tx.Rule("en-EN", "Yes", "Igen"))[1:] == [tx.Rule("en-EN", "Yes", "Igen")]
    for bad in ('{"version": 2, "rules": []}', "{", '{"version": 1, "rules": [{"lang": "en-EN"}]}', "[]",
                '{"version": 1, "rules": [{"lang": "../x", "find": "a", "text": "b"}]}',
                '{"version": 1, "rules": [{"lang": "en-EN", "find": "a", "text": " "}]}'):
        with pytest.raises(tx.TextsError):
            tx.load_rules(bad)


def test_warnings():
    assert tx.warnings("Harmony wood", "Boldog") == []
    assert "%2 is missing" in " ".join(tx.warnings("%1 of %2 left", "%1 left"))
    assert "%3 is extra" in " ".join(tx.warnings("%1", "%1 %3"))
    assert not tx.warnings("50% of it", "100% of it")
    assert "<b> is missing" in " ".join(tx.warnings("<b>Hi</b>", "Hi</b>"))
    assert "cut off" in " ".join(tx.warnings("Yes", "Certainly"))
    assert tx.warnings("Yes", "Yessir") == []
    assert "Emoji" in " ".join(tx.warnings("Harmony wood", "Wood 🎄"))
    assert tx.text_error(" ") and tx.text_error("a\x07") and tx.text_error("x" * 1001)
    assert not tx.text_error("a\nb")
    assert tx.from_line(tx.to_line("a\nb")) == tx.from_line(r"a\nb") == "a\nb"


def test_search():
    index = tx.Index(qm.QmFile(EN), {(*SCENT[1], ""): "Karácsony"})
    assert [h.original for h in index.search("yes")] == ["Yes", "YES"]  # the same words: the most used first
    assert len(index.search("yes")[0].places) == 2 and index.search("yes")[0].areas == "Hmi, Phone"
    assert [h.original for h in index.search("KARACS")] == ["Cosmic cuir"]  # by what it shows now, without accents
    assert index.search("cosmic")[0].shown == ("Karácsony",)
    assert [h.original for h in index.search("second first")] == ["First line\nSecond line"]
    assert index.search("") == index.search("nothing like this") == []


def test_the_scent_preset_finds_its_texts():
    f = qm.QmFile(EN)
    assert [tx.preset_original(f, key) for _, key in tx.PRESETS[0].fields] == ["Harmony wood", "Cosmic cuir", "Aerodrive"]
    assert tx.preset_original(f, ("X", "y", "")) is None


# --- the app's files ---------------------------------------------------------------------------------

def test_files():
    assert set(uu.files_of("texts")) == {"start.d/48-texts.sh", "etc/texts.conf", "share/texts/settings",
                                         "share/texts/nac-texts.service"}
    assert "texts" in uu.SWITCHED
    for path in (tx.START, tx.CONF, tx.DESCRIPTION, tx.UNIT_FILE):
        assert b"\r" not in rf.read(path)
    assert rf.read(tx.CONF) == tx.render_conf(False)
    assert not tx.parse_conf(tx.render_conf(False).decode()) and tx.parse_conf(tx.render_conf(True).decode())


def test_the_start_up_step_never_holds_the_interface_up():
    unit = rf.read(tx.UNIT_FILE).decode()
    # not in the firmware update mode, and not needed by anything
    assert "ConditionPathExists=!/run/prohibit_service_start" in unit
    assert re.search(r"^TimeoutStartSec=[1-5]$", unit, re.MULTILINE)
    assert "Before=ovip-sys-hmi-uifwkmasterprocess.service" in unit
    assert not re.search(r"^(Requires|RequiredBy|BindsTo|OnFailure)=", unit, re.MULTILINE)
    assert f"ConditionPathExists={tx.DATA}/armed" in unit and f"ExecStart=/bin/sh {tx.START} --early" in unit


def test_commands_fit_the_console():
    from nac_manager.shell.command_runner import CommandRunner
    from nac_manager.transports.serial_uart import MockTransport

    runner = CommandRunner(MockTransport())
    for cmd in (tx.status_command(), tx.originals_command(), tx.current_language_command(),
                tx.fetch_command(tx.LANGUAGES)):
        assert len(runner._frame(cmd, "0" * 16).encode()) <= 1000


def test_what_the_nac_prints_is_read():
    st = tx.parse_status("TX_ENABLED=1\nTX_LANGUAGES=31\nTX_MOUNTED=2\nTX_STATE=on\n")
    assert (st.installed, st.enabled, st.languages, st.mounted, st.describe()) == (True, True, 31, 2, "on")
    assert tx.parse_status("TX_NOT_INSTALLED\n").describe() == "not installed"
    assert tx.parse_current_language("HMILanguages/en-EN\nHMILanguages/hu-HU\n") == "hu-HU"
    assert tx.parse_current_language("HMILanguages/en-EN\n") == tx.parse_current_language("") == "en-EN"
    sums = tx.parse_originals(f"{'a' * 64}  en-EN.qm\n{'b' * 64}  hu-HU.qm\nsha256sum: x\n")
    assert sums == {"en-EN": "a" * 64, "hu-HU": "b" * 64}


# --- 48-texts.sh, with fake mounts ----------------------------------------------------------------------

# A mounted language file is a line in $T/mounts; the folder view (orig) is a copy
FAKE_MOUNT = r"""#!/bin/sh
echo "mount $*" >> "$T/calls"
case "$*" in
  *remount*) [ ! -f "$T/readonly" ]; exit ;;
  *"$T/orig") cp "$T"/lang/* "$T/orig/"; exit ;;
esac
[ "$(cat "$T/broken" 2>/dev/null)" != "${3##*/}" ] || exit 1
echo "ubi $3 ubifs rw 0 0" >> "$T/mounts"
"""
FAKE_UMOUNT = r"""#!/bin/sh
echo "umount $*" >> "$T/calls"
case "$1" in "$T/orig") rm -f "$T"/orig/*; exit ;; esac
grep -v " $1 " "$T/mounts" > "$T/m.new"; mv "$T/m.new" "$T/mounts"
"""
# $T/cut: the car is switched off while the script waits for the interface
FAKE_SLEEP = """#!/bin/sh
[ ! -f "$T/cut" ] || { echo cut >> "$T/confirm.log"; kill $PPID; }
"""
FAKE_SYSTEMCTL = r"""#!/bin/sh
case "$1" in
  show) echo "MainPID=$(cat "$T/pid")" ;;
  is-active) [ "$(cat "$T/pid")" != 0 ] ;;
esac
"""


class Nac:
    def __init__(self, tmp: Path):
        self.t = tmp
        b = tmp / "bin"
        b.mkdir()
        for name, body in (("mount", FAKE_MOUNT), ("umount", FAKE_UMOUNT), ("systemctl", FAKE_SYSTEMCTL),
                           ("sleep", FAKE_SLEEP), ("flock", "#!/bin/sh\nexit 0\n"),
                           ("sync", "#!/bin/sh\nexit 0\n")):
            (b / name).write_text(body.replace("\\$", "$"), newline="\n")
            (b / name).chmod(0o755)
        for name in ("lang", "orig", "systemd", "custom", "custom/etc", "custom/share", "custom/share/texts"):
            (tmp / name).mkdir()
        for lang, data in ORIGINALS.items():
            (tmp / "lang" / f"{lang}.qm").write_bytes(data)
        (tmp / "mounts").write_text("ubi0_51 / ubifs ro 0 0\n", newline="\n")
        (tmp / "pid").write_text("77\n", newline="\n")
        (tmp / "proc/77").mkdir(parents=True)
        self.language("en-EN")
        self.firmware("42")
        (tmp / "custom/share/texts/nac-texts.service").write_bytes(rf.read(tx.UNIT_FILE))
        self.switch(True)
        self.data = tmp / "custom" / "texts"
        script = rf.read(tx.START).decode()
        for name, value in (("CUSTOM", "custom"), ("Q", "lang"), ("SYSTEMD", "systemd"), ("R", "."),
                            ("OSRELEASE", "os-release"), ("MOUNTS", "mounts"), ("PROC", "proc")):
            script, n = re.subn(rf"(?m)^{name}=/.*$", f"{name}={tmp.as_posix()}" + ("" if value == "." else f"/{value}"),
                                script)
            assert n == 1, f"the script's paths changed: update the test ({name})"
        script, n = re.subn(r"(?m)^GIVE_UP=60 ", "GIVE_UP=5 ", script)   # each check starts programs
        assert n == 1
        (tmp / "48-texts.sh").write_text(script, newline="\n")

    def firmware(self, build: str) -> None:
        (self.t / "os-release").write_text(f'NAME="x"\nBUILD_ID="NAC_{build}#1"\n', newline="\n")

    def language(self, lang: str) -> None:
        (self.t / "proc/77/maps").write_text(f"7 r--p 0 b3:02 1 /x/HMILanguages/en-EN.qm\n8 r--p 0 b3:02 2 /x/HMILanguages/{lang}.qm\n", newline="\n")

    def switch(self, on: bool) -> None:
        (self.t / "custom/etc/texts.conf").write_bytes(tx.render_conf(on))

    def run(self, *args: str) -> str:
        env = {"PATH": f"{(self.t / 'bin').as_posix()}:/usr/bin:/bin", "T": self.t.as_posix()}
        r = subprocess.run([SH, (self.t / "48-texts.sh").as_posix(), *args], capture_output=True, text=True, env=env)
        assert not r.stderr, r.stderr
        return r.stdout

    def put(self, *rules: tx.Rule) -> str:
        new = self.data / "new"
        new.mkdir(parents=True)
        with tarfile.open(fileobj=io.BytesIO(tx.build_set(rules, ORIGINALS).archive())) as tar:
            tar.extractall(new, filter="data")
        return self.run("--install")

    def boot(self, *, confirmed: bool = True) -> str:
        """A restart: the early step, then (unless the car was switched off before) the rest."""
        for name in ("mounts", "mounted", "state", "early.log", "confirm.log"):
            (self.t / name).unlink(missing_ok=True)
        (self.t / "mounts").write_text("ubi0_51 / ubifs ro 0 0\n", newline="\n")
        (self.t / "cut").unlink(missing_ok=True)
        if not confirmed:
            (self.t / "cut").touch()
        self.run("--early")
        self.finished()
        if confirmed:
            self.run()
        return self.early

    def finished(self) -> str:
        """The early step's log, once the part in the background is done too."""
        log = self.early = (self.t / "early.log").read_text()
        confirm = self.t / "confirm.log"
        end = time.monotonic() + 30
        while "mounted: " in log and not (confirm.exists() and confirm.read_text()):
            assert time.monotonic() < end, "the part in the background didn't end"
            time.sleep(0.05)
        return (self.t / "early.log").read_text()

    def mounted(self) -> list[str]:
        return re.findall(r"/([a-z]{2}-[A-Z]{2})\.qm ", (self.t / "mounts").read_text())

    @property
    def state(self) -> str:
        return tx.parse_status(self.run("--status")).state


ALL = tx.Rule("en-EN", "Harmony wood", "Boldog", True)


@pytest.fixture
def nac(tmp_path):
    return Nac(tmp_path)


@needs_sh
def test_48_shows_the_texts_from_the_next_start(nac):
    out = nac.put(ALL)
    assert "TX_TAKEN" in out and nac.state == "on from the next start of the NAC"
    assert nac.mounted() == []       # nothing changes while the NAC runs
    assert (nac.t / "systemd/nac-texts.service").read_bytes() == rf.read(tx.UNIT_FILE)
    calls = (nac.t / "calls").read_text().splitlines()
    assert calls.index("mount -o remount,rw /") < calls.index("mount -o remount,ro /")

    assert nac.boot().startswith("mounted: en-EN hu-HU\n")
    assert not (nac.data / "language").exists()    # English, which is always among the first
    assert nac.mounted() == ["en-EN", "hu-HU"] and nac.state == "on"
    assert not (nac.data / "tries").exists()   # the interface was seen running
    st = tx.parse_status(nac.run("--status"))
    assert st.enabled and st.languages == st.mounted == 2


@needs_sh
def test_48_mounts_what_the_interface_reads_first(nac):
    script = nac.t / "48-texts.sh"
    script.write_text(script.read_text().replace("\nFIRST=3 ", "\nFIRST=1 "), newline="\n")
    nac.language("hu-HU")
    nac.put(ALL)
    nac.boot()
    assert (nac.data / "language").read_text() == "hu-HU\n"
    assert nac.boot().startswith("mounted: hu-HU\n")
    assert "then: en-EN" in (nac.t / "early.log").read_text()
    assert nac.mounted()[0] == "hu-HU" and sorted(nac.mounted()) == ["en-EN", "hu-HU"]
    # one that couldn't be mounted at first is, once the NAC has started
    (nac.t / "broken").write_text("en-EN.qm\n", newline="\n")
    nac.boot(confirmed=False)
    assert "mounting en-EN failed" in nac.finished()
    (nac.t / "broken").unlink()
    nac.run()
    assert sorted(nac.mounted()) == ["en-EN", "hu-HU"] and nac.state == "on"


@needs_sh
def test_48_off_and_without_texts(nac):
    assert "no changed texts yet" in nac.run()
    nac.switch(False)
    nac.put(ALL)
    assert nac.state == "off" and not (nac.t / "systemd/nac-texts.service").exists()
    assert nac.boot() == "off\n" and nac.mounted() == []
    nac.switch(True)
    nac.run()
    nac.boot()
    assert nac.mounted()
    nac.switch(False)
    nac.run()
    assert nac.state == "off from the next start of the NAC"
    nac.boot()
    assert nac.mounted() == [] and (nac.data / "set/rules.json").exists()   # the changes are kept


@needs_sh
def test_48_after_a_firmware_update(nac):
    nac.put(ALL)
    nac.firmware("43")   # other firmware, the same language files: checked again, then shown
    assert "not checked for this firmware" in nac.boot() and nac.mounted() == []
    assert nac.state == "on from the next start of the NAC"
    nac.boot()
    assert nac.mounted()
    nac.firmware("44")
    (nac.t / "lang/hu-HU.qm").write_bytes(EN)
    for _ in range(2):
        nac.boot()
        assert nac.mounted() == [] and "made for another firmware" in nac.state


@needs_sh
@pytest.mark.parametrize("damage", [lambda p: p.unlink(), lambda p: p.write_bytes(b""),
                                    lambda p: p.write_bytes(p.read_bytes()[:-1])])
def test_48_a_damaged_file_leaves_the_factory_texts(nac, damage):
    nac.put(ALL)
    damage(nac.data / "set/hu-HU.qm")
    assert "missing or damaged" in nac.boot() and nac.mounted() == []
    assert "hu-HU.qm is damaged" in nac.state and not (nac.data / "armed").exists()


@needs_sh
def test_48_refuses_a_set_that_did_not_arrive_whole(nac):
    nac.put(ALL)
    before = (nac.data / "set/manifest").read_bytes()
    new = nac.data / "new"
    new.mkdir()
    (new / "manifest").write_bytes(before)
    (new / "en-EN.qm").write_bytes(b"half")
    assert "TX_REFUSED=en-EN.qm is damaged" in nac.run("--install")
    assert (nac.data / "set/manifest").read_bytes() == before and not new.exists()
    nac.boot()
    assert nac.mounted()     # the earlier one still works


@needs_sh
def test_48_switches_itself_off_when_the_interface_does_not_come_back(nac):
    nac.put(ALL)
    for _ in range(3):
        assert "mounted" in nac.boot(confirmed=False)
    assert "switched off after 3 starts" in nac.boot() and nac.mounted() == []
    assert "wasn't seen running after 3 starts" in nac.state
    nac.boot()
    assert nac.mounted() == []      # and stays off
    nac.switch(False)
    nac.run()
    nac.switch(True)
    nac.run()
    nac.boot()
    assert nac.mounted() and nac.state == "on"      # off and on: another try


@needs_sh
def test_48_switches_itself_off_when_the_interface_stays_down(nac):
    nac.put(ALL)
    (nac.t / "pid").write_text("0\n", newline="\n")
    nac.boot()
    assert "didn't stay up" in nac.state and not (nac.data / "armed").exists()
    (nac.t / "pid").write_text("77\n", newline="\n")
    nac.boot()
    assert nac.mounted() == []
    nac.put(tx.Rule("en-EN", "Yes", "Sure"))        # another set: another try
    nac.boot()
    assert nac.mounted() == ["en-EN"] and nac.state == "on"


@needs_sh
def test_48_without_the_boot_hook(nac):
    """Nothing starts the normal run then: the start-up step must see for itself that the interface runs."""
    nac.put(ALL)
    for _ in range(5):
        (nac.t / "confirm.log").unlink(missing_ok=True)
        (nac.t / "mounts").write_text("ubi0_51 / ubifs ro 0 0\n", newline="\n")
        nac.run("--early")
        nac.finished()
        assert nac.mounted() and not (nac.data / "tries").exists()


@needs_sh
def test_48_all_or_nothing(nac):
    nac.put(ALL)
    (nac.t / "broken").write_text("hu-HU.qm\n", newline="\n")
    assert "mounting hu-HU failed" in nac.boot() and nac.mounted() == []


@needs_sh
def test_48_a_root_filesystem_that_can_not_be_written(nac):
    (nac.t / "readonly").touch()
    nac.put(ALL)
    assert "can't write the start-up step" in nac.state


@needs_sh
def test_48_goes_on_after_a_power_cut_between_two_moves(nac):
    nac.put(ALL)
    (nac.data / "set").rename(nac.data / "old")
    assert "not checked" in nac.boot()
    assert nac.state == "on from the next start of the NAC"
    nac.boot()
    assert nac.mounted()


@needs_sh
def test_48_a_newer_set_while_the_old_one_is_mounted(nac):
    nac.put(ALL)
    nac.boot()
    # the kernel then names the files of the old one so
    text = (nac.t / "mounts").read_text().replace(".qm ", r".qm\040(deleted) ")
    (nac.t / "mounts").write_text(text, newline="\n")
    nac.put(tx.Rule("en-EN", "Yes", "Sure"))
    assert nac.state == "on from the next start of the NAC"
    assert tx.parse_status(nac.run("--status")).mounted == 2
    assert nac.run("--early") == "" and "already mounted" in (nac.t / "early.log").read_text()


@needs_sh
def test_48_clear_and_remove(nac):
    nac.put(ALL)
    assert "TX_CLEARED" in nac.run("--clear")
    assert not (nac.data / "set").exists() and not (nac.data / "armed").exists()
    nac.put(ALL)
    assert "TX_REMOVED" in nac.run("--remove")
    assert not nac.data.exists() and not list((nac.t / "systemd").iterdir())
    nac.put(ALL)
    assert "TX_REMOVED" in nac.run("--unhook")      # undoing the installation keeps the changes
    assert (nac.data / "set/rules.json").exists() and not list((nac.t / "systemd").iterdir())


# --- the actions ---------------------------------------------------------------------------------------------

class FakeNac:
    """The manager's connection: answers its commands with what a NAC would, and keeps what is copied to it."""

    def __init__(self, installed: bool = True, free_kb: int = 85000):
        self.files: dict[str, bytes] = {}
        self.commands: list[str] = []
        self.installed, self.enabled, self.free_kb, self.refuse = installed, False, free_kb, ""
        self.current = "en-EN"
        self.downloads = 0

    def rules(self) -> list[tx.Rule]:
        return tx.load_rules(self.files["rules.json"]) if "rules.json" in self.files else []

    def upload(self, path: str, data: bytes) -> bool:
        self.files[path] = data
        return True

    def download(self, command: str, timeout: float = 0) -> bytes:
        self.downloads += 1
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode="w:gz") as tar:
            for lang in re.findall(r"([a-z]{2}-[A-Z]{2})\.qm", command):
                info = tarfile.TarInfo(f"{lang}.qm")
                info.size = len(ORIGINALS[lang])
                tar.addfile(info, io.BytesIO(ORIGINALS[lang]))
        return out.getvalue()

    def answer(self, c: str) -> str:
        if "TX_RAN" in c:
            if tx.CONF in self.files:
                self.enabled = tx.parse_conf(self.files[tx.CONF].decode())
            if "--install" in c:
                if self.refuse:
                    return f"TX_REFUSED={self.refuse}\nTX_RAN"
                with tarfile.open(fileobj=io.BytesIO(self.archive)) as tar:
                    self.files["rules.json"] = tar.extractfile("rules.json").read()
                return "TX_TAKEN\nTX_RAN"
            if "--clear" in c:
                self.files.pop("rules.json", None)
                return "TX_CLEARED\nTX_RAN"
            return "TX_REMOVED\nTX_RAN"
        if "--status" in c:
            if not self.installed:
                return "TX_NOT_INSTALLED"
            state = "on from the next start of the NAC" if self.enabled else "off"
            return f"TX_ENABLED={int(self.enabled)}\nTX_MOUNTED=0\nTX_STATE={state}"
        if "COPY_BAD" in c:   # remote_files.finish_command
            path = re.match(r"F=(\S+);", c)[1]
            self.files[path] = self.files.pop(path + ".tmp")
            self.installed |= path == tx.START
            return "COPY=written"
        if "TX_UNPACKED" in c:
            self.archive = self.files.pop(tx.UPLOAD)
            return "TX_UNPACKED"
        if "df -k" in c:
            return f"/dev/ubi0_17 115664 30368 {self.free_kb} 26% /Data/mnt-wt"
        if "TX_NO_RULES" in c:
            return "TX_RULES\n" + self.files["rules.json"].decode() if "rules.json" in self.files else "TX_NO_RULES"
        if "sha256sum ??-??.qm" in c:
            return "\n".join(f"{hashlib.sha256(d).hexdigest()}  {n}.qm" for n, d in ORIGINALS.items())
        if "HMILanguages/" in c:
            return f"HMILanguages/{self.current}"
        return "ok yes PSSH_HOOK TX_DELETED USB_RECORDED USB_FORGOTTEN".replace(" ", "\n")

    def run(self, command: str, timeout: float = 10.0) -> CommandResult:
        self.commands.append(command)
        return CommandResult(command, 0, self.answer(command))


@pytest.fixture(autouse=True)
def cache(tmp_path_factory, monkeypatch):
    monkeypatch.setattr(tx, "CACHE", tmp_path_factory.mktemp("languages"))


def act(fake: FakeNac, action_id: str, **kwargs) -> JournalEntry:
    import nac_manager.app  # noqa: F401  registers the actions
    from nac_manager.actions.registry import get_action

    action = get_action(action_id, fake)
    action.uploader = fake
    assert action.plan(**kwargs).nac_commands
    if issues := action.check(**kwargs):
        return JournalEntry(action_name=action_id, status=ActionStatus.FAILED, error="; ".join(issues))
    return action.apply(JournalEntry(action_name=action_id), **kwargs)


def test_put_texts_on_a_nac_without_the_app():
    fake = FakeNac(installed=False)
    said = []
    entry = act(fake, "texts_apply", rules=[ALL.to_json()], enabled=True, status=said.append)
    assert entry.status == ActionStatus.VERIFIED, entry.error
    assert fake.installed and fake.enabled and fake.rules() == [ALL] and said
    assert entry.after_state["changed"] == "4 texts in 2 languages"
    with tarfile.open(fileobj=io.BytesIO(fake.archive)) as tar:
        assert sorted(tar.getnames()) == ["en-EN.qm", "hu-HU.qm", "manifest", "rules.json"]
        assert qm.QmFile(tar.extractfile("hu-HU.qm").read()).keys[(*SCENT[0], "")] == "Boldog"
    # again: the originals come from this PC's cache; the switch stays as it is
    entry = act(fake, "texts_apply", rules=[], enabled=None)
    assert entry.status == ActionStatus.VERIFIED and fake.rules() == [] and fake.enabled and fake.downloads == 1


def test_put_texts_reports_what_went_wrong():
    entry = act(FakeNac(free_kb=9000), "texts_apply", rules=[ALL.to_json()])
    assert entry.status == ActionStatus.FAILED and "not enough free space" in entry.error
    fake = FakeNac()
    fake.refuse = "en-EN.qm is damaged"
    assert "refused the new texts: en-EN.qm is damaged" in act(fake, "texts_apply", rules=[ALL.to_json()]).error
    entry = act(FakeNac(), "texts_apply", rules=[tx.Rule("en-EN", "Old", "x").to_json()])
    assert entry.status == ActionStatus.FAILED and "none of the texts" in entry.error
    assert "damaged" in act(FakeNac(), "texts_apply", rules=[{"lang": "en-EN"}]).error
    from nac_manager.actions.texts import ApplyTexts
    assert "over SSH" in ApplyTexts(FakeNac()).check(rules=[])[0]


def test_a_download_that_arrives_damaged_is_not_used():
    fake = FakeNac()
    good = fake.download
    fake.download = lambda c, timeout=0: good(c)[:-40]
    with pytest.raises(tx.TextsError, match="intact"):
        tx.fetch(fake, tx.read_originals(fake), ["en-EN"])
    fake.download = good
    with pytest.raises(tx.TextsError, match="intact"):
        tx.fetch(fake, {"en-EN": "0" * 64}, ["en-EN"])
    assert not list(tx.CACHE.iterdir())


def test_undoing_the_installation_keeps_the_changes():
    from nac_manager.actions.registry import get_action

    fake = FakeNac()
    action = get_action("texts_install", fake)
    action.uploader = fake
    entry = action.undo(action.apply(JournalEntry(action_name="texts_install")))
    assert entry.status == ActionStatus.UNDONE
    assert "--unhook" in " ".join(fake.commands) and "--remove" not in " ".join(fake.commands)


def test_a_line_separator_in_a_text_is_no_line_end():
    fake, separator = FakeNac(), chr(0x2028)
    rules = [tx.Rule("en-EN", f"a{separator}b", f"c{separator}d")]
    fake.files["rules.json"] = tx.dump_rules(rules)
    assert tx.read_rules(fake) == rules


def test_switch_and_remove():
    from nac_manager.actions.texts import load_settings_values

    fake = FakeNac()
    assert load_settings_values(fake)[0] == {"enabled": False}
    assert act(fake, "texts_settings", enabled=True).status == ActionStatus.VERIFIED and fake.enabled
    assert act(fake, "texts_remove").status == ActionStatus.VERIFIED
    assert "--remove" in " ".join(fake.commands)
    # a USB stick removed the app: what that leaves is still cleaned up
    fake = FakeNac(installed=False)
    assert act(fake, "texts_remove").status == ActionStatus.VERIFIED and "--remove" in " ".join(fake.commands)
    assert act(FakeNac(installed=False), "texts_install").status == ActionStatus.VERIFIED
    entry = act(FakeNac(installed=False), "texts_settings", enabled=True)
    assert entry.status == ActionStatus.FAILED and "install it first" in entry.error


# --- the editor ----------------------------------------------------------------------------------------------------

@pytest.fixture
def manager(tmp_path):
    from nac_manager.app import NACManager
    from nac_manager.config import AppConfig

    cfg = AppConfig()
    cfg.journal.path = str(tmp_path / "j.db")
    m = NACManager(cfg)
    m.open_journal()
    m._runner = FakeNac()
    m._runner.channel = "ssh"
    type(m).connected, saved = property(lambda self: True), type(m).__dict__["connected"]
    yield m
    type(m).connected = saved
    m.close_journal()


def editor_app(manager):
    from nac_manager.tui.texts import TextsEditor
    from textual.app import App

    from nac_manager.tui.app import NACManagerApp

    class Host(App):
        CSS = NACManagerApp.CSS   # its general rules must not break the editor's layout

        def on_mount(self) -> None:
            self.push_screen(TextsEditor(manager))

    return Host()


async def test_editor_changes_a_text(manager):
    from textual.widgets import Button, Checkbox, Input, OptionList, Static

    app = editor_app(manager)
    async with app.run_test(size=(150, 45)) as pilot:
        await settle(pilot, lambda: app.screen._index)
        screen = app.screen
        apply = screen.query_one("#tx-apply", Button)
        assert apply.disabled
        screen.query_one("#tx-search", Input).value = "harm"
        await settle(pilot, lambda: screen._hits)
        await settle(pilot, lambda: screen._hit)
        if not screen._hit:
            screen.query_one("#tx-results", OptionList).focus()
            await pilot.press("down", "enter")
            await settle(pilot, lambda: screen._hit)
        assert "2 places" in str(screen.query_one("#tx-where", Static).render())
        new = screen.query_one("#tx-new", Input)
        new.value = "Boldog karácsonyt mindenkinek"
        await settle(pilot, lambda: "cut off" in str(screen.query_one("#tx-warnings", Static).render()))
        assert "cut off" in str(screen.query_one("#tx-warnings", Static).render())
        new.value = ""
        await settle(pilot, lambda: screen.query_one("#tx-change", Button).disabled)
        assert screen.query_one("#tx-change", Button).disabled
        new.value = "Boldog"
        screen.query_one("#tx-all", Checkbox).value = True
        await settle(pilot, lambda: not screen.query_one("#tx-change", Button).disabled)
        await pilot.click("#tx-change")
        await settle(pilot, lambda: screen._rules)
        assert screen._rules == [ALL] and not apply.disabled
        assert "→ Boldog" in str(screen.query_one("#tx-results", OptionList).get_option_at_index(0).prompt)

        await pilot.click("#tx-apply")
        await settle(pilot, lambda: screen._saved)
        assert manager._runner.rules() == [ALL] and apply.disabled
        assert "switched off" in str(screen.query_one("#tx-status", Static).render())
        screen.query_one("#tx-enabled", Checkbox).value = True
        # a button takes no second click for a moment after the first
        await settle(pilot, lambda: not apply.disabled and not apply.has_class("-active"))
        await pilot.click("#tx-apply")
        await settle(pilot, lambda: manager._runner.enabled and not screen._busy)
        assert "after the NAC restarts" in str(screen.query_one("#tx-status", Static).render())

        # undone, and closing asks first
        await pilot.click("#tx-undo")
        await settle(pilot, lambda: not screen._rules)
        await pilot.press("escape")
        await pilot.pause()
        assert app.screen is not screen
        await pilot.click("#tx-stay")
        await settle(pilot, lambda: app.screen is screen)
        assert app.screen is screen and manager._runner.rules() == [ALL]


async def test_editor_scent_preset_and_some_places(manager):
    from textual.widgets import Button, Checkbox, Input, SelectionList

    manager._runner.current = "hu-HU"
    app = editor_app(manager)
    async with app.run_test(size=(150, 45)) as pilot:
        await settle(pilot, lambda: app.screen._index)
        screen = app.screen
        assert screen._lang == "hu-HU"
        await pilot.click("#tx-open-preset-0")
        await settle(pilot, lambda: app.screen is not screen and app.screen.query("#tx-preset-2"))
        first, last = (app.screen.query_one(f"#tx-preset-{i}", Input) for i in (0, 2))
        assert (first.value, last.value) == ("Harmónia fa", "Aerodrive")
        first.value = "Boldog"
        await pilot.pause()
        await pilot.click("#tx-preset-ok")
        await settle(pilot, lambda: screen._rules)
        assert screen._rules == [tx.Rule("hu-HU", "Harmónia fa", "Boldog", True)]   # only the changed one

        screen._select(screen._index.hits["Igen"])
        await pilot.pause()
        screen.query_one("#tx-new", Input).value = "Persze"
        screen.query_one("#tx-some", Checkbox).value = True
        places = screen.query_one("#tx-places", SelectionList)
        places.deselect_all()
        await settle(pilot, lambda: screen.query_one("#tx-change", Button).disabled)
        assert screen.query_one("#tx-change", Button).disabled      # no place chosen
        places.select(("PHONE_0001", "phone_1_Button_Yes", ""))
        await settle(pilot, lambda: not screen.query_one("#tx-change", Button).disabled)
        await pilot.click("#tx-change")
        await settle(pilot, lambda: len(screen._rules) == 2)
        assert screen._rules[1].only == (("PHONE_0001", "phone_1_Button_Yes", ""),)
        # everywhere after all: the change with some places is replaced
        screen.query_one("#tx-some", Checkbox).value = False
        change = screen.query_one("#tx-change", Button)
        await settle(pilot, lambda: not change.disabled and not change.has_class("-active"))
        await pilot.click("#tx-change")
        await settle(pilot, lambda: screen._rules[1].only is None)
        assert screen._rules[1:] == [tx.Rule("hu-HU", "Igen", "Persze")]


@pytest.mark.parametrize("size", [(207, 57), (120, 35), (100, 30)])
async def test_editor_fits_the_window(manager, size):
    app = editor_app(manager)
    async with app.run_test(size=size) as pilot:
        await settle(pilot, lambda: app.screen._index)
        await pilot.pause()
        for name in ("search", "language", "results", "new", "change", "changes", "apply", "enabled", "undo", "close",
                     "status"):
            region = app.screen.query_one(f"#tx-{name}").region
            assert region.area and region in app.screen.query_one("#tx-box").region, name
        await pilot.click("#tx-open-preset-0")
        await settle(pilot, lambda: app.screen.query("#tx-preset-2"))
        await pilot.pause()
        for name in ("preset-0", "preset-2", "preset-ok", "preset-cancel"):
            region = app.screen.query_one(f"#tx-{name}").region
            assert region.area and region in app.screen.query_one("#tx-preset-box").region, name


async def test_editor_without_a_connection(manager):
    from textual.widgets import Button, Static

    manager._runner.channel = "uart"
    app = editor_app(manager)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert "Connect over SSH" in str(app.screen.query_one("#tx-status", Static).render())
        assert "Connect over SSH" in str(app.screen.query_one("#tx-found", Static).render())
        assert app.screen.query_one("#tx-apply", Button).disabled


def test_tasks_are_wired():
    import nac_manager.app  # noqa: F401
    from nac_manager.tasks import coerce_values, get_task
    from nac_manager.tui.task_navigation import APP_GROUPS, TEXT

    assert APP_GROUPS["texts"] == ("texts_install", "texts_settings", "texts_remove")
    assert all(t in TEXT for t in APP_GROUPS["texts"])
    settings = get_task("texts_settings")
    values, errors = coerce_values(settings, {"enabled": True})
    assert not errors
    assert any("ENABLED=1" in c for c in settings.plans(values, None)[0][1].nac_commands)  # type: ignore[arg-type]
