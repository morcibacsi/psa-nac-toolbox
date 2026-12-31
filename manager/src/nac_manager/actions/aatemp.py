"""The outside temperature over Android Auto: install, settings, remove. See nac_manager.aatemp."""

from __future__ import annotations

import time
from typing import Any

from nac_manager import aatemp as at
from nac_manager import remote_files
from nac_manager import usbupdate as uu
from nac_manager.actions.base import Action, ActionParam, ActionPlan
from nac_manager.actions.registry import register
from nac_manager.models import ActionStatus, DangerLevel, JournalEntry, Reversibility
from nac_manager.permanent_ssh import parse_status as parse_pssh_status
from nac_manager.permanent_ssh import status_command as pssh_status_command
from nac_manager.shell.quoting import shell_quote

NAME = "Outside temperature in Android Auto"
NEXT_START = "if it doesn't show: restart the NAC once (Android Auto was opened before this was on)"
# 67-aatemp.sh's results that mean it can't work on this NAC
BAD = ("error", "off: no ", "off: Android Auto's window")


def _fail(journal: JournalEntry, start: float, error: str) -> JournalEntry:
    journal.status = ActionStatus.FAILED
    journal.error = error
    journal.duration = time.time() - start
    return journal


def _settings_from(kwargs: dict[str, Any]) -> at.AatempSettings:
    s = at.AatempSettings()
    for key in at.KEYS:
        value = kwargs.get(key.lower())
        if value not in (None, ""):
            setattr(s, key, int(value))
    return s


def load_settings_values(runner: Any) -> tuple[dict[str, Any] | None, str]:
    s = at.parse_read_conf(runner.run(at.read_conf_command(), timeout=10.0).stdout)
    if s is None:
        return None, f"{at.CONF} isn't on the NAC (not installed?): showing the defaults"
    return ({key.lower(): bool(getattr(s, key)) if key in at.SWITCHES else getattr(s, key) for key in at.KEYS},
            f"loaded from the NAC ({at.CONF})")


def _state(state: str) -> dict[str, str]:
    return {NAME: state, **({"note": NEXT_START} if state == "on" else {})}


@register
class InstallAatemp(Action):
    id = "aatemp_install"
    name = f"Install {NAME}"
    description = "Copy the script and the box to the NAC, write the default settings (off) if there are none"
    category = "custom"
    danger = DangerLevel.LOW
    reversibility = Reversibility.FULLY
    params: list[ActionParam] = []

    def check(self, **kwargs: Any) -> list[str]:
        return []

    def plan(self, **kwargs: Any) -> ActionPlan:
        return ActionPlan(
            nac_commands=[
                f"copy {at.START}, {at.COLUMN} and {at.DESCRIPTION}",
                f"write {at.CONF} with the defaults (ENABLED=0), only if it doesn't exist",
                f"sh {at.START}  (restarts nothing)",
            ],
            undo_commands=["switch it off, delete the files (settings kept)"],
            description="The outside temperature in a small box over Android Auto",
        )

    def apply(self, journal: JournalEntry, **kwargs: Any) -> JournalEntry:
        start = time.time()
        journal.status = ActionStatus.RUNNING
        dirs = " ".join(shell_quote(p.rsplit("/", 1)[0]) for p in (at.START, at.CONF, at.DESCRIPTION))
        r = self._runner.run(f"mkdir -p {dirs} && echo ok", timeout=15.0)
        if "ok" not in r.stdout:
            return _fail(journal, start, f"Could not prepare the folders: {r.stdout}")
        have_conf = "yes" in self._runner.run(f"[ -f {shell_quote(at.CONF)} ] && echo yes", timeout=5.0).stdout
        try:
            files = [(at.COLUMN, "644"), (at.DESCRIPTION, "644"), (at.START, "755")]
            for path, mode in files + ([] if have_conf else [(at.CONF, "644")]):
                remote_files.copy(self._runner, path, remote_files.read(path), mode, uploader=self.uploader)
        except remote_files.CopyError as e:
            return _fail(journal, start, str(e))
        state = at.parse_state(self._runner.run(at.apply_command(), timeout=30.0).stdout)
        if state is None or state.startswith(BAD):
            return _fail(journal, start, f"Installed, but {state or 'the script did not answer'}")
        hook = parse_pssh_status(self._runner.run(pssh_status_command(), timeout=10.0).stdout).hook
        journal.after_state = {
            **_state(state),
            "settings": f"{at.CONF} ({'kept' if have_conf else 'defaults written: ENABLED=0, switch it on in the settings'})",
            "applied at boot": "yes" if hook else
            "NO: the boot hook isn't installed (Enable SSH access with 'Keep after reboot' installs it)",
            "USB updates": uu.record(self._runner, "aatemp"),
        }
        journal.status = ActionStatus.VERIFIED
        journal.duration = time.time() - start
        return journal

    def undo(self, journal: JournalEntry) -> JournalEntry:
        r = self._runner.run(at.remove_command(keep_settings=True), timeout=30.0)
        uu.forget(self._runner, "aatemp")
        journal.status = ActionStatus.UNDONE if "AT_REMOVED" in r.stdout else ActionStatus.UNDO_FAILED
        return journal


SETTING_PARAMS = [
    ActionParam(key.lower(), f"{key}: {at.HELP[key]}", type="bool" if key in at.SWITCHES else "int",
                required=False, default=False if key in at.SWITCHES else 0)
    for key in at.KEYS
]


@register
class AatempSettingsAction(Action):
    id = "aatemp_settings"
    name = f"{NAME} settings"
    description = f"Write {at.CONF} and apply it (restarts nothing)"
    category = "custom"
    danger = DangerLevel.LOW
    reversibility = Reversibility.FULLY
    params = SETTING_PARAMS

    def check(self, **kwargs: Any) -> list[str]:
        return [f"{k}: {v}" for k, v in _settings_from(kwargs).errors().items()]

    def plan(self, **kwargs: Any) -> ActionPlan:
        text = at.render_conf(_settings_from(kwargs)).decode()
        return ActionPlan(
            nac_commands=[f"write {at.CONF}:"] + [f"  {line}" for line in text.splitlines()
                                                    if line and not line.startswith("#")]
                         + [f"sh {at.START}  (restarts nothing)"],
            description="Change the settings of the outside temperature in Android Auto",
        )

    def apply(self, journal: JournalEntry, **kwargs: Any) -> JournalEntry:
        start = time.time()
        journal.status = ActionStatus.RUNNING
        settings = _settings_from(kwargs)
        if "yes" not in self._runner.run(f"[ -f {shell_quote(at.START)} ] && echo yes", timeout=5.0).stdout:
            return _fail(journal, start, f"{at.START} isn't on the NAC: run {NAME}: install")
        try:
            res = remote_files.copy(self._runner, at.CONF, at.render_conf(settings), "644", uploader=self.uploader)
        except remote_files.CopyError as e:
            return _fail(journal, start, str(e))
        state = at.parse_state(self._runner.run(at.apply_command(), timeout=30.0).stdout)
        if state is None or state.startswith(BAD):
            return _fail(journal, start, f"Settings written, but {state or 'the script did not answer'}")
        journal.after_state = {**_state(state), "settings": at.CONF + (" (unchanged)" if not res.changed else "")}
        if res.backup:
            journal.after_state["previous settings kept as"] = res.backup
        journal.status = ActionStatus.VERIFIED
        journal.duration = time.time() - start
        return journal


@register
class RemoveAatemp(Action):
    id = "aatemp_remove"
    name = f"Remove {NAME}"
    description = "Take the box away and delete its files"
    category = "custom"
    danger = DangerLevel.LOW
    reversibility = Reversibility.IRREVERSIBLE
    params = [ActionParam("keep_settings", "Keep the settings file", type="bool", required=False, default=True)]

    def check(self, **kwargs: Any) -> list[str]:
        return []

    def plan(self, **kwargs: Any) -> ActionPlan:
        files = [at.START, at.COLUMN, at.DESCRIPTION] + ([] if kwargs.get("keep_settings", True) else [at.CONF])
        return ActionPlan(nac_commands=[f"sh {at.START} with ENABLED=0", f"rm {' '.join(files)}"],
                          description=f"Remove {NAME}")

    def apply(self, journal: JournalEntry, **kwargs: Any) -> JournalEntry:
        start = time.time()
        keep = bool(kwargs.get("keep_settings", True))
        r = self._runner.run(at.remove_command(keep), timeout=30.0)
        if "AT_REMOVED" not in r.stdout:
            return _fail(journal, start, f"Removal failed: {r.stdout}")
        uu.forget(self._runner, "aatemp")
        journal.after_state = {NAME: "removed", "settings": "kept" if keep else "deleted"}
        journal.status = ActionStatus.VERIFIED
        journal.duration = time.time() - start
        return journal
