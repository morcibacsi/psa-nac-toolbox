"""Install, remove and check NAC UNCHAINED's features (Tasks > External patches)."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from nac_manager import unchained as un
from nac_manager.actions.base import Action, ActionPlan
from nac_manager.actions.registry import register
from nac_manager.external import ExternalError
from nac_manager.models import ActionStatus, DangerLevel, JournalEntry, Reversibility


class _UnchainedAction(Action):
    """*source*: the release's zip; *features*: their numbers."""
    category = "custom"
    danger = DangerLevel.HIGH
    reversibility = Reversibility.PARTIAL
    verb = ""

    def check(self, **kwargs: Any) -> list[str]:
        return [] if Path(kwargs.get("source", "")).is_file() else ["the release's zip isn't there"]

    def plan(self, **kwargs: Any) -> ActionPlan:
        return ActionPlan(description=self.description,
                          nac_commands=[f"sh {un.SCRIPT} start {self.verb} {' '.join(kwargs.get('features', []))}"])

    def _args(self, release: un.Release, nac: un.Status, params: dict[str, Any]) -> tuple[list[str], list[str]]:
        """The numbers to work on and the script's arguments."""
        numbers = sorted(set(params["features"]))
        if missing := [n for n in numbers if n not in release.features]:
            raise ExternalError(f"This release doesn't have {', '.join(missing)}: open the release it came from")
        return numbers, [self.verb, *numbers]

    def apply(self, journal: JournalEntry, **kwargs: Any) -> JournalEntry:
        start = time.time()
        lines: list[str] = []
        show = kwargs.get("log") or (lambda text: None)

        def log(line: str) -> None:
            lines.append(line)
            show(line)

        state: dict[str, Any] = {}
        try:
            release = un.load_release(Path(kwargs["source"]))
            state["release"] = f"{release.tag} ({release.commit[:10]})"
            nac = un.read_status(self._runner, release, self.uploader)
            if nac.busy:
                raise ExternalError("Another job is still running on the NAC")
            numbers, args = self._args(release, nac, kwargs)
            if not numbers:
                raise ExternalError("Nothing to do")
            result = un.run_job(self._runner, self.uploader, release, args, numbers, log,
                                kwargs.get("status") or (lambda text: None))
        except (ExternalError, OSError) as e:
            journal.status = ActionStatus.FAILED
            journal.error = str(e)
        else:
            state.update(done=" ".join(result.done), failed=" ".join(result.failed))
            if result.code == "0" and not result.failed:
                journal.status = ActionStatus.VERIFIED
            else:
                journal.status = ActionStatus.PARTIALLY_APPLIED if result.done else ActionStatus.FAILED
                journal.error = ("The job was cut off on the NAC (did it restart?)" if result.code == "lost"
                                 else f"Failed: {', '.join(result.failed) or 'see the log'}")
        if lines:
            state["log"] = "\n".join(lines[-400:])
        journal.after_state = state
        journal.duration = time.time() - start
        return journal


@register
class UnchainedInstall(_UnchainedAction):
    id = "unchained_install"
    name = "Install NAC UNCHAINED features"
    description = "Run the author's installers for the chosen features, and for those installed from another release"
    verb = "install"

    def _args(self, release: un.Release, nac: un.Status, params: dict[str, Any]) -> tuple[list[str], list[str]]:
        plan = un.plan_install(release, params["features"], nac)
        if plan.errors:
            raise ExternalError("; ".join(plan.errors))
        answers = params.get("answers") or {}
        items = []
        for n in plan.numbers:
            answer = answers.get(n, "")
            if answer and answer not in dict(release.features[n].answers):
                raise ExternalError(f"{n}: not one of its answers: {answer}")
            items.append(f"{n}={answer}" if answer else n)
        return plan.numbers, [self.verb, nac.firmware, release.tag, release.commit, *items]


@register
class UnchainedRemove(_UnchainedAction):
    id = "unchained_remove"
    name = "Remove NAC UNCHAINED features"
    description = "Run the author's uninstallers for the chosen features"
    verb = "remove"


@register
class UnchainedCheck(_UnchainedAction):
    id = "unchained_check"
    name = "Check what removed NAC UNCHAINED features left"
    description = "Run the author's check-clean.sh for the chosen features (it only reads)"
    danger = DangerLevel.LOW
    reversibility = Reversibility.READ_ONLY
    verb = "check"
