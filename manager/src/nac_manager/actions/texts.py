"""Texts: install, switch, put the changed texts on the NAC, remove. See nac_manager.texts.
The changes themselves are made in the editor (tui/texts.py)."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from nac_manager import remote_files
from nac_manager import texts as tx
from nac_manager import usbupdate as uu
from nac_manager.actions.base import Action, ActionParam, ActionPlan
from nac_manager.actions.registry import register
from nac_manager.models import ActionStatus, DangerLevel, JournalEntry, Reversibility
from nac_manager.nac_ssh import SshError
from nac_manager.permanent_ssh import parse_status as parse_pssh_status
from nac_manager.permanent_ssh import status_command as pssh_status_command
from nac_manager.shell.quoting import shell_quote

# 48 waits up to 60 s for another run, then hashes the set and the originals (~4 s for all)
APPLY_TIMEOUT = 120.0
ROOT_NOTE = (f"when switched on, once: remount / read-write, copy {tx.UNIT_FILE} to "
             "/etc/systemd/system (the early start-up step), remount it read-only")


def _fail(journal: JournalEntry, start: float, error: str) -> JournalEntry:
    journal.status = ActionStatus.FAILED
    journal.error = error
    journal.duration = time.time() - start
    return journal


def _done(journal: JournalEntry, start: float) -> JournalEntry:
    journal.status = ActionStatus.VERIFIED
    journal.duration = time.time() - start
    return journal


def _status(runner: Any) -> tx.Status:
    return tx.parse_status(runner.run(tx.status_command(), timeout=15.0).stdout)


def _run_script(runner: Any, argument: str = "") -> str:
    r = runner.run(f"sh {shell_quote(tx.START)} {argument}".strip() + "; echo TX_RAN", timeout=APPLY_TIMEOUT)
    if "TX_RAN" not in r.stdout:
        raise tx.TextsError("no answer from the start-up script on the NAC")
    return r.stdout


def _install_files(runner: Any, uploader: Any) -> bool:
    """Put the app's files on the NAC. Returns whether its settings file was there already."""
    dirs = " ".join(shell_quote(d) for d in (f"{tx.CUSTOM}/etc", f"{tx.CUSTOM}/start.d",
                                             tx.DESCRIPTION.rsplit("/", 1)[0]))
    if "ok" not in runner.run(f"mkdir -p {dirs} && echo ok", timeout=15.0).stdout:
        raise tx.TextsError("could not make the folders on the NAC")
    for path, mode in ((tx.START, "755"), (tx.DESCRIPTION, "644"), (tx.UNIT_FILE, "644")):
        remote_files.copy(runner, path, remote_files.read(path), mode, uploader=uploader)
    have_conf = "yes" in runner.run(f"[ -f {shell_quote(tx.CONF)} ] && echo yes", timeout=5.0).stdout
    if not have_conf:
        remote_files.copy(runner, tx.CONF, remote_files.read(tx.CONF), "644", uploader=uploader)
    return have_conf


def _boot_hook(runner: Any) -> str:
    hook = parse_pssh_status(runner.run(pssh_status_command(), timeout=10.0).stdout).hook
    return "yes" if hook else ("NO: the boot hook isn't installed (Set up SSH access with 'Keep after reboot' "
                               "installs it)")


def load_settings_values(runner: Any) -> tuple[dict[str, Any] | None, str]:
    st = _status(runner)
    if not st.installed:
        return None, "Texts isn't installed: showing the defaults"
    return {"enabled": st.enabled}, f"loaded from the NAC ({st.state or 'not run yet'})"


@register
class InstallTexts(Action):
    id = "texts_install"
    name = "Install Texts"
    description = "Copy the start-up script and settings of Texts to the NAC (switched off if new)"
    category = "custom"
    danger = DangerLevel.LOW
    reversibility = Reversibility.FULLY
    params: list[ActionParam] = []

    def check(self, **kwargs: Any) -> list[str]:
        return []

    def plan(self, **kwargs: Any) -> ActionPlan:
        return ActionPlan(
            nac_commands=[f"copy {tx.START}, {tx.DESCRIPTION} and {tx.UNIT_FILE}",
                          f"write {tx.CONF} with the defaults (ENABLED=0), only if it doesn't exist",
                          f"sh {tx.START}", ROOT_NOTE],
            undo_commands=["remove Texts (your changes and the settings file stay)"],
            description="Texts: your own words in the NAC's interface",
        )

    def apply(self, journal: JournalEntry, **kwargs: Any) -> JournalEntry:
        start = time.time()
        journal.status = ActionStatus.RUNNING
        step = self._add_substep(journal, "copy_files")
        try:
            have_conf = _install_files(self._runner, self.uploader)
            _run_script(self._runner)
        except (remote_files.CopyError, tx.TextsError) as e:
            self._complete_substep(step, "error")
            return _fail(journal, start, str(e))
        self._complete_substep(step, "done")
        journal.after_state = {
            "Texts": _status(self._runner).describe(),
            "settings": f"{tx.CONF} ({'kept' if have_conf else 'defaults written: switched off'})",
            "checked at boot": _boot_hook(self._runner),
            "USB updates": uu.record(self._runner, "texts"),
        }
        return _done(journal, start)

    def undo(self, journal: JournalEntry) -> JournalEntry:
        try:
            undone = _remove(self._runner, self.uploader, keep_settings=True, keep_changes=True)
        except (remote_files.CopyError, tx.TextsError) as e:
            undone, journal.error = False, str(e)
        journal.status = ActionStatus.UNDONE if undone else ActionStatus.UNDO_FAILED
        return journal


SETTING_PARAMS = [ActionParam("enabled", "ENABLED: show your own texts (after the NAC restarts)", type="bool",
                              required=False, default=False)]


def _write_switch(runner: Any, uploader: Any, enabled: bool) -> None:
    remote_files.copy(runner, tx.CONF, tx.render_conf(enabled), "644", uploader=uploader)


@register
class TextsSettings(Action):
    id = "texts_settings"
    name = "Texts settings"
    description = f"Switch your own texts on or off ({tx.CONF}), from the next start of the NAC"
    category = "custom"
    danger = DangerLevel.MEDIUM
    reversibility = Reversibility.FULLY
    params = SETTING_PARAMS

    def check(self, **kwargs: Any) -> list[str]:
        return []

    def plan(self, **kwargs: Any) -> ActionPlan:
        on = bool(kwargs.get("enabled"))
        return ActionPlan(nac_commands=[f"write {tx.CONF}: ENABLED={int(on)}", f"sh {tx.START}",
                                        *([ROOT_NOTE] if on else [])],
                          description="Switch your own texts on or off")

    def apply(self, journal: JournalEntry, **kwargs: Any) -> JournalEntry:
        start = time.time()
        journal.status = ActionStatus.RUNNING
        on = bool(kwargs.get("enabled"))
        if not _status(self._runner).installed:
            return _fail(journal, start, "Texts isn't installed: install it first")
        try:
            _write_switch(self._runner, self.uploader, on)
            _run_script(self._runner)
        except (remote_files.CopyError, tx.TextsError) as e:
            return _fail(journal, start, str(e))
        st = _status(self._runner)
        journal.after_state = {"Texts": st.describe()}
        if st.enabled != on or (on and st.state.startswith("off")):
            return _fail(journal, start, f"Settings written, but Texts is {st.describe()}")
        return _done(journal, start)


@register
class ApplyTexts(Action):
    """Build the changed language files and put them on the NAC (the editor's button)."""

    id = "texts_apply"
    name = "Put the changed texts on the NAC"
    description = "Make changed copies of the NAC's language files and store them on the NAC"
    category = "custom"
    danger = DangerLevel.MEDIUM
    reversibility = Reversibility.PARTIAL
    params = [ActionParam("rules", "The changes, as the editor keeps them"),
              ActionParam("enabled", "Switch Texts on", type="bool", required=False, default=None)]

    def check(self, **kwargs: Any) -> list[str]:
        try:
            [tx.Rule.from_json(r) for r in kwargs.get("rules") or []]
        except tx.TextsError as e:
            return [str(e)]
        if not (getattr(self.uploader, "upload", None) and getattr(self.uploader, "download", None)):
            return ["the texts can only be changed over SSH (Tasks > Set up SSH access)"]
        return []

    def plan(self, **kwargs: Any) -> ActionPlan:
        return ActionPlan(
            nac_commands=[f"read the originals in {tx.LANGUAGE_DIR} (never changed)",
                          f"copy the changed files to {tx.DATA}/set, checked by SHA-256", f"sh {tx.START}", ROOT_NOTE],
            undo_commands=["Edit texts: undo the changes there, or switch Texts off"],
            description="Your own texts, from the next start of the NAC",
        )

    def apply(self, journal: JournalEntry, **kwargs: Any) -> JournalEntry:
        start = time.time()
        journal.status = ActionStatus.RUNNING
        rules = [tx.Rule.from_json(r) for r in kwargs.get("rules") or []]
        say: Callable[[str], None] = kwargs.get("status") or (lambda _text: None)
        try:
            state = self._put(journal, rules, kwargs.get("enabled"), say)
        except (remote_files.CopyError, tx.TextsError, SshError, OSError) as e:
            for step in journal.substeps:
                if step["status"] == "running":
                    self._complete_substep(step, "error")
            return _fail(journal, start, str(e))
        st = _status(self._runner)
        journal.after_state = {"Texts": st.describe(), **state}
        if st.enabled and rules and st.state.startswith("off"):
            return _fail(journal, start, f"The texts are on the NAC, but Texts is {st.describe()}")
        return _done(journal, start)

    def _put(self, journal: JournalEntry, rules: list[tx.Rule], enabled: bool | None,
             say: Callable[[str], None]) -> dict[str, str]:
        runner = self._runner
        step = self._add_substep(journal, "install")
        say("Checking the app on the NAC…")
        _install_files(runner, self.uploader)
        recorded = uu.record(runner, "texts")
        self._complete_substep(step, "done")
        state = {"checked at boot": _boot_hook(runner), "USB updates": recorded}

        built = None
        if rules:
            step = self._add_substep(journal, "build")
            say("Reading the NAC's own texts…")
            sums = tx.read_originals(runner)
            needed = tx.needed_languages(rules, sums)
            originals = tx.fetch(self.uploader, sums, needed)
            say(f"Making {len(needed)} language file{'s' if len(needed) != 1 else ''}…")
            built = tx.build_set(rules, originals)
            self._complete_substep(step, "done", languages=len(built.files), texts=built.changed)
            state["changed"] = f"{built.changed} texts in {len(built.files)} languages"
            if built.unused:
                state["not in this firmware"] = ", ".join(tx.to_line(r.find) for r in built.unused)
            if not built.files:
                raise tx.TextsError("nothing to change: none of the texts is in this NAC's firmware, "
                                    "or they are the same as the originals")

        step = self._add_substep(journal, "copy")
        if built is None:
            out = _run_script(runner, "--clear")
            if "TX_CLEARED" not in out:
                raise tx.TextsError(f"the old texts weren't deleted: {out.strip()}")
        else:
            say("Copying them to the NAC…")
            self._upload(built)
            out = _run_script(runner, "--install")
            if "TX_TAKEN" not in out:
                why = next((line.split("=", 1)[1] for line in out.splitlines() if line.startswith("TX_REFUSED=")), "")
                raise tx.TextsError(f"the NAC refused the new texts: {why or out.strip()}")
        self._complete_substep(step, "done")

        if enabled is not None:
            _write_switch(runner, self.uploader, enabled)
            _run_script(runner)
        return state

    def _upload(self, built: tx.TextSet) -> None:
        data, archive, upload = built.archive(), tx.UPLOAD, shell_quote(tx.UPLOAD)
        new = shell_quote(f"{tx.DATA}/new")
        r = self._runner.run(f"rm -rf {new} {upload}*; mkdir -p {new} && df -k {new} | tail -n 1", timeout=30.0)
        # BusyBox: "<device> <total> <used> <free> <use%> <folder>", the device maybe on a line of its own
        numbers = [int(f) for f in r.stdout.split() if f.isdigit()]
        need = built.size_kb + len(data) // 1024 + tx.RESERVE_KB
        if len(numbers) < 3:
            raise tx.TextsError(f"can't tell how much space is free on the NAC: {r.stdout.strip()}")
        if numbers[-1] < need:
            self._runner.run(f"rm -rf {new}", timeout=30.0)
            raise tx.TextsError(f"not enough free space on the NAC: {need // 1024} MB needed, "
                                f"{numbers[-1] // 1024} MB free. If you put texts on it since it last started, "
                                "restart the NAC first: that frees the old ones")
        if not self.uploader.upload(archive, data):
            raise tx.TextsError("the files didn't reach the NAC: is SSH still connected?")
        r = self._runner.run(f"tar -xzf {upload} -C {new} && echo TX_UNPACKED; rm -f {upload}", timeout=120.0)
        if "TX_UNPACKED" not in r.stdout:
            self._runner.run(f"rm -rf {new}", timeout=30.0)
            raise tx.TextsError(f"unpacking on the NAC failed: {r.stdout.strip()}")


def _remove(runner: Any, uploader: Any, *, keep_settings: bool, keep_changes: bool = False) -> bool:
    files = [tx.START, f"{tx.START}.bak", tx.DESCRIPTION, f"{tx.DESCRIPTION}.bak", tx.UNIT_FILE, f"{tx.UNIT_FILE}.bak"]
    files += [] if keep_settings else [tx.CONF, f"{tx.CONF}.bak"]
    if not _status(runner).installed:   # e.g. a USB stick removed it, which leaves the changes and the start-up step
        if "ok" not in runner.run(f"mkdir -p {shell_quote(f'{tx.CUSTOM}/start.d')} && echo ok", timeout=15.0).stdout:
            raise tx.TextsError("the NAC didn't answer")
        remote_files.copy(runner, tx.START, remote_files.read(tx.START), "755", uploader=uploader)
    if "TX_REMOVED" not in _run_script(runner, "--unhook" if keep_changes else "--remove"):
        return False
    r = runner.run(f"rm -f {' '.join(shell_quote(f) for f in files)}; "
                   f"rmdir {shell_quote(tx.DESCRIPTION.rsplit('/', 1)[0])} 2>/dev/null; echo TX_DELETED", timeout=15.0)
    uu.forget(runner, "texts")
    return "TX_DELETED" in r.stdout


@register
class RemoveTexts(Action):
    id = "texts_remove"
    name = "Remove Texts"
    description = "Back to the NAC's own texts: delete your changes, the start-up step and the app's files"
    category = "custom"
    danger = DangerLevel.MEDIUM
    reversibility = Reversibility.IRREVERSIBLE
    params = [ActionParam("keep_settings", "Keep the settings file", type="bool", required=False, default=True)]

    def check(self, **kwargs: Any) -> list[str]:
        return []

    def plan(self, **kwargs: Any) -> ActionPlan:
        return ActionPlan(nac_commands=[f"rm -r {tx.DATA} (your changes too)",
                                        "remount / read-write, delete nac-texts.service, remount it read-only",
                                        f"rm {tx.START} and the app's other files"],
                          warnings=["Your list of changes is deleted too"],
                          description="Remove Texts")

    def apply(self, journal: JournalEntry, **kwargs: Any) -> JournalEntry:
        start = time.time()
        keep = bool(kwargs.get("keep_settings", True))
        try:
            removed = _remove(self._runner, self.uploader, keep_settings=keep)
        except (remote_files.CopyError, tx.TextsError) as e:
            return _fail(journal, start, str(e))
        if not removed:
            return _fail(journal, start, "Removal failed: the start-up step couldn't be deleted")
        journal.after_state = {"Texts": "removed; the NAC's own texts are back after its next start",
                               "settings": "kept" if keep else "deleted"}
        return _done(journal, start)
