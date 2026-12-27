"""Open a URL in the NAC's browser (Connected Apps). See nac_manager.browser."""

from __future__ import annotations

import time
from typing import Any

from nac_manager import browser, brw_startpage
from nac_manager.actions.base import Action, ActionParam, ActionPlan
from nac_manager.actions.registry import register
from nac_manager.models import ActionStatus, DangerLevel, JournalEntry, Reversibility


@register
class OpenUrl(Action):
    id = "browser_open_url"
    name = "Open a URL in the browser"
    description = "Load a URL into the NAC's browser (Connected Apps) and show it"
    category = "custom"
    danger = DangerLevel.LOW
    reversibility = Reversibility.PARTIAL
    params = [
        ActionParam("url", "URL (http://, https://, data:, file://)", presets=browser.URL_PRESETS),
        ActionParam("show", "Bring up the browser screen", type="bool", required=False, default=True),
    ]

    def check(self, **kwargs: Any) -> list[str]:
        problem = browser.check_url(str(kwargs.get("url") or ""))
        return [problem] if problem else []

    def plan(self, **kwargs: Any) -> ActionPlan:
        url = str(kwargs.get("url") or "")
        commands = [
            f"find the browser's page window ({browser.ENGINE} /Browser getPageWindows)",
            f"load {url} into it (conn.brw.IWebPageWindow.load)",
        ]
        if kwargs.get("show", True):
            commands.append(f"show the browser screen ({browser.PORTAL} sltShowPortalBrowserScreen 0)")
        return ActionPlan(
            nac_commands=commands,
            undo_commands=["(none: the browser keeps this page until something else is loaded)"],
            description="Open a URL in Connected Apps",
        )

    def apply(self, journal: JournalEntry, **kwargs: Any) -> JournalEntry:
        start = time.time()
        journal.status = ActionStatus.RUNNING
        url = str(kwargs["url"]).strip()
        show = bool(kwargs.get("show", True))
        try:
            r = self._runner.run(browser.open_url_command(url, show), timeout=20.0)
        except ValueError as e:  # the UART console's line limit
            journal.status = ActionStatus.FAILED
            journal.error = f"{e}. Connect over SSH for a URL this long."
            journal.duration = time.time() - start
            return journal
        _finish(journal, browser.parse_open(r.stdout), r.stdout, show, "loaded")
        journal.duration = time.time() - start
        return journal


@register
class ReloadPage(Action):
    id = "browser_reload"
    name = "Reload the browser page"
    description = "Reload the page the NAC's browser (Connected Apps) shows now"
    category = "custom"
    danger = DangerLevel.LOW
    reversibility = Reversibility.FULLY
    params = [
        ActionParam("show", "Bring up the browser screen", type="bool", required=False, default=True),
    ]

    def check(self, **kwargs: Any) -> list[str]:
        return []

    def plan(self, **kwargs: Any) -> ActionPlan:
        commands = [
            f"find the browser's page window ({browser.ENGINE} /Browser getPageWindows)",
            "reload its page (conn.brw.IWebPageWindow.reload)",
        ]
        if kwargs.get("show", True):
            commands.append(f"show the browser screen ({browser.PORTAL} sltShowPortalBrowserScreen 0)")
        return ActionPlan(nac_commands=commands, undo_commands=["(nothing to undo)"],
                          description="Reload the page in Connected Apps")

    def apply(self, journal: JournalEntry, **kwargs: Any) -> JournalEntry:
        start = time.time()
        journal.status = ActionStatus.RUNNING
        show = bool(kwargs.get("show", True))
        r = self._runner.run(browser.reload_command(show), timeout=20.0)
        _finish(journal, browser.parse_open(r.stdout), r.stdout, show, "reloaded")
        journal.duration = time.time() - start
        return journal


def _finish(journal: JournalEntry, res: browser.OpenResult, stdout: str, show: bool, done: str) -> None:
    journal.after_state = {"page window": res.window or "-", "page now": res.url or "-"}
    if show:
        journal.after_state["browser screen"] = "shown" if res.shown else "NOT shown"
    if res.error or not res.loaded:
        journal.status = ActionStatus.FAILED
        journal.error = res.error or f"no answer from the browser: {stdout[-200:]}"
    elif show and not res.shown:
        journal.status = ActionStatus.PARTIALLY_APPLIED
        journal.error = f"the page was {done}, but the browser screen didn't come up"
    else:
        journal.status = ActionStatus.VERIFIED


@register
class SetStartPage(Action):
    id = "browser_set_start_page"
    name = "Set the browser start page"
    description = "Set the NAC's start page (coding value URL_PSA); it persists across reboots"
    category = "custom"
    danger = DangerLevel.MEDIUM           # writes a secured coding value
    reversibility = Reversibility.FULLY   # set it back to the factory URL
    needs_console = False                 # SSH only (NSM over dbus-send + PCL)
    params = [
        ActionParam("url", "Start page URL (http://, https://, data:, file://)",
                    presets=browser.URL_PRESETS),
    ]

    def check(self, **kwargs: Any) -> list[str]:
        problem = brw_startpage.check_url(str(kwargs.get("url") or ""))
        return [problem] if problem else []

    def plan(self, **kwargs: Any) -> ActionPlan:
        url = str(kwargs.get("url") or "")
        factory = browser.URL_PRESETS[0][0] if browser.URL_PRESETS else "the factory URL"
        return ActionPlan(
            nac_commands=[
                f"make the NSM session {brw_startpage.SESSION} Active (SetSessionState) -- "
                "the secured store's write gate",
                f"write URL_PSA = {url} ({brw_startpage.URLPSA_BIN} -w)",
                f"restore {brw_startpage.SESSION} to how it was",
                "read the start page back",
            ],
            undo_commands=[f"run this task again with the factory URL ({factory})"],
            warnings=["Connected Apps keeps its current page until it restarts "
                      "(Browser: restart, or a reboot)."],
            description="Set the NAC start page (URL_PSA)",
        )

    def apply(self, journal: JournalEntry, **kwargs: Any) -> JournalEntry:
        start = time.time()
        journal.status = ActionStatus.RUNNING
        url = str(kwargs["url"]).strip()
        problem = brw_startpage.check_url(url)
        if problem:
            journal.status = ActionStatus.FAILED
            journal.error = problem
            journal.duration = time.time() - start
            return journal
        r = self._runner.run(brw_startpage.write_command(url), timeout=30.0)
        res = brw_startpage.parse_write(r.stdout)
        journal.after_state = {
            "start page": res.url_after or "-",
            "kind": res.kind_after or "-",
            "wrote": f"{res.wrote} bytes" if res.wrote else "-",
            "session restored": "yes" if res.restored else "NO",
        }
        if res.error:
            tail = "" if res.url_after else f": {r.stdout[-200:]}"
            journal.status = ActionStatus.FAILED
            journal.error = res.error + tail
        elif res.url_after != url:
            journal.status = ActionStatus.PARTIALLY_APPLIED
            journal.error = f"wrote {res.wrote} bytes, but the start page read back as {res.url_after!r}"
        else:
            journal.status = ActionStatus.VERIFIED
        if not res.restored:
            note = (f"{brw_startpage.SESSION} may not have been restored to its "
                    "previous state (a reboot clears it)")
            journal.error = f"{journal.error}; {note}" if journal.error else note
            if journal.status == ActionStatus.VERIFIED:
                journal.status = ActionStatus.PARTIALLY_APPLIED
        journal.duration = time.time() - start
        return journal
