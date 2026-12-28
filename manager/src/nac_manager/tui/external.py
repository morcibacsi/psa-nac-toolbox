"""External patches: NAC UNCHAINED's features, from the author's releases
(Tasks > External patches; docs/development/EXTERNAL_PATCHES_PLAN.md)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rich.markup import escape
from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, OptionList, RichLog, Select, SelectionList, Static
from textual.widgets.option_list import Option
from textual.widgets.selection_list import Selection

from nac_manager import external
from nac_manager import unchained as un
from nac_manager.app import NACManager
from nac_manager.models import ActionStatus
from nac_manager.tui.worker_errors import WorkerErrorMixin

MIXING = "Mixing features from different sources can have unwanted side effects."
# Shown as markup
ABOUT = (f"{un.NAME} is made by other people, not by this project. The manager downloads their release from GitHub "
         "and runs their own installers on the NAC, as root. Use it at your own risk.\n"
         f"[$warning]Warning: {MIXING}[/]\n"
         f"{un.URL}\nLicence: {un.LICENSE}")


class AskScreen(ModalScreen[str | None]):
    """A question with a few answers; None: cancelled."""
    BINDINGS = [Binding("escape", "cancel", show=False)]
    CSS = """
    AskScreen { align: center middle; }
    #ext-ask-box { width: 96; max-width: 96%; height: auto; max-height: 90%; padding: 1 2;
                   border: thick $warning; background: $surface; }
    #ext-ask-box OptionList { height: auto; max-height: 10; margin: 1 0; }
    """

    def __init__(self, message: str, answers: list[tuple[str, str]]) -> None:
        super().__init__()
        self._message, self._answers = message, answers

    def compose(self) -> ComposeResult:
        with Vertical(id="ext-ask-box"):
            yield Static(self._message, markup=False)
            yield OptionList(*(Option(Text(text)) for _, text in self._answers), id="ext-ask-answers")
            yield Button("Cancel", id="ext-ask-cancel")

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(self._answers[event.option_index][0])

    def on_button_pressed(self) -> None:
        self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)


class ExternalPatches(WorkerErrorMixin, ModalScreen[None]):
    BINDINGS = [Binding("escape", "close", show=False)]
    CSS = """
    ExternalPatches { align: center middle; }
    #ext-box { width: 96%; height: 96%; border: round $primary; background: $surface; padding: 0 1; overflow-y: auto; }
    #ext-title { text-style: bold; color: $accent; }
    #ext-about { height: auto; color: $text-muted; }
    #ext-mixing { height: auto; color: $warning; }
    #ext-source { height: 3; }
    #ext-source Select { width: 30; }
    #ext-source Input { width: 1fr; }
    #ext-source Button, #ext-buttons Button { min-width: 8; margin-right: 1; }
    #ext-nac { height: auto; }
    #ext-features { height: 2fr; min-height: 6; }
    #ext-detail { height: 4; color: $text-muted; }
    #ext-buttons { height: 3; }
    #ext-status { height: 2; }  /* fixed: the buttons above mustn't move */
    #ext-log { height: 1fr; min-height: 4; border: solid $primary-darken-2; }
    """

    def __init__(self, manager: NACManager) -> None:
        super().__init__()
        self.manager = manager
        self._release: un.Release | None = None
        self._status: un.Status | None = None
        self._busy = False
        self._job = False  # something is being changed on the NAC

    # --- layout ------------------------------------------------------------------

    def compose(self) -> ComposeResult:
        with Vertical(id="ext-box"):
            yield Static(f"External patches: {un.NAME}", id="ext-title")
            yield Static(f"Made by other people, not by this project: {un.URL}", id="ext-about", markup=False)
            yield Static(f"Warning: {MIXING}", id="ext-mixing", markup=False)
            with Horizontal(id="ext-source"):
                yield Select([], prompt="No release downloaded yet", id="ext-release")
                yield Button("Download newest", id="ext-download", variant="primary")
                yield Input(placeholder="or a downloaded zip's path", id="ext-zip")
                yield Button("Open zip", id="ext-open")
            yield Static("", id="ext-nac")
            yield SelectionList[str](id="ext-features")
            yield Static("", id="ext-detail", markup=False)
            with Horizontal(id="ext-buttons"):
                yield Button("Install", id="ext-install", variant="success", disabled=True)
                yield Button("Update all", id="ext-update", disabled=True)
                yield Button("Remove", id="ext-remove", variant="warning", disabled=True)
                yield Button("Check removed", id="ext-check", disabled=True)
                yield Button("Reboot", id="ext-reboot", disabled=True)
                yield Button("Close", id="ext-close")
            yield Static("", id="ext-status")
            yield RichLog(id="ext-log", wrap=True, max_lines=3000)

    def on_mount(self) -> None:
        self._show_kept()
        if not self.query_one("#ext-release", Select).is_blank():
            return  # its Changed event opens it
        self._say("Download a release to see its features.")

    def _say(self, message: str) -> None:
        self.query_one("#ext-status", Static).update(message)

    def _line(self, line: str) -> None:
        self.query_one("#ext-log", RichLog).write(Text(line))

    def _show_kept(self, chosen: Path | None = None) -> None:
        """The downloaded releases in the list; *chosen* (or the last downloaded) is opened."""
        paths = external.kept(un.REPO)
        if chosen and chosen not in paths:
            paths.insert(0, chosen)
        select = self.query_one("#ext-release", Select)
        with self.prevent(Select.Changed):
            select.set_options([(p.stem, str(p)) for p in paths])
        if paths:
            select.value = str(chosen or paths[0])

    def _set_busy(self, busy: bool, job: bool = False) -> None:
        self._busy, self._job = busy, busy and job
        for selector in ("#ext-release", "#ext-download", "#ext-open", "#ext-zip", "#ext-close"):
            self.query_one(selector).disabled = busy and (job or selector != "#ext-close")
        self._update_buttons()

    def _chosen(self) -> list[str]:
        return sorted(self.query_one("#ext-features", SelectionList).selected)

    def _update_buttons(self) -> None:
        st = self._status
        ready = bool(self._release and st and not st.busy) and not self._busy
        chosen = self._chosen()
        installed = st.installed if st else {}
        self.query_one("#ext-install", Button).disabled = not (ready and chosen)
        self.query_one("#ext-update", Button).disabled = not (ready and installed)
        self.query_one("#ext-remove", Button).disabled = not (ready and any(n in installed for n in chosen))
        self.query_one("#ext-check", Button).disabled = not (ready and any(n not in installed for n in chosen))
        self.query_one("#ext-reboot", Button).disabled = not self.manager.connected or self._busy

    # --- the release and the NAC's state --------------------------------------------

    @on(Select.Changed, "#ext-release")
    def _release_chosen(self, event: Select.Changed) -> None:
        if isinstance(event.value, str) and not self._busy:
            self._open(Path(event.value))

    @on(Button.Pressed, "#ext-open")
    @on(Input.Submitted, "#ext-zip")
    def _open_zip(self) -> None:
        text = self.query_one("#ext-zip", Input).value.strip().strip('"')
        if not text or self._busy:
            return
        path = Path(text).expanduser().absolute()
        if not path.is_file():
            self._say(f"[red]There is no file {escape(str(path))}[/]")
            return
        select = self.query_one("#ext-release", Select)
        if select.value == str(path):
            self._open(path)
        else:
            self._show_kept(path)

    @on(Button.Pressed, "#ext-download")
    def _download_pressed(self) -> None:
        self._set_busy(True)
        self._say("Asking GitHub for the newest release…")
        self._download()

    @work(thread=True, exit_on_error=False, group="external")
    def _download(self) -> None:
        call = self.app.call_from_thread
        last = 0

        def progress(size: int) -> None:
            nonlocal last
            if size - last >= 1 << 20:
                last = size
                call(self._say, f"Downloading… {size >> 20} MB")

        try:
            remote = external.newest(un.REPO)
            path = external.download(un.REPO, remote, progress)
        except external.ExternalError as e:
            call(self._failed, str(e))
            return
        call(self._downloaded, path)

    def _downloaded(self, path: Path) -> None:
        self._set_busy(False)
        select = self.query_one("#ext-release", Select)
        if select.value == str(path):
            self._open(path)  # it was the newest already
        else:
            self._show_kept(path)

    def _failed(self, error: str) -> None:
        self._set_busy(False)
        self._say(f"[red]{escape(error)}[/]")

    def _open(self, path: Path) -> None:
        self._set_busy(True)
        self._say("Reading the release…")
        self._read(path, self.manager.runner if self.manager.connected else None)

    @work(thread=True, exit_on_error=False, group="external")
    def _read(self, path: Path, runner: Any) -> None:
        call = self.app.call_from_thread
        release, status, note = None, None, ""
        try:
            release = un.load_release(path)
            if runner is None or self.manager.channel != "ssh":
                note = "[yellow]Connect over SSH from the Dashboard to install: this shows only what the release has.[/]"
            else:
                call(self._say, "Checking the NAC…")
                status = un.read_status(runner, release, runner)
        except (external.ExternalError, OSError, RuntimeError) as e:
            note = f"[red]{escape(str(e))}[/]"
        call(self._show, release, status, note)

    def _show(self, release: un.Release | None, status: un.Status | None, note: str) -> None:
        self._release, self._status = release, status
        listing = self.query_one("#ext-features", SelectionList)
        listing.clear_options()
        if release:
            listing.add_options([Selection(self._prompt(n), n) for n in release.features])
        self.query_one("#ext-detail", Static).update("")
        self._show_nac()
        self._set_busy(False)
        if status and status.busy:
            note = "[yellow]A job is still running on the NAC. Open the release again in a minute.[/]"
        self._say(note)

    def _show_nac(self) -> None:
        lines = []
        if self._release and not self._release.known:
            lines.append("[yellow]This manager was checked with " + ", ".join(un.KNOWN.values())
                         + ". Nobody checked it with this release.[/]")
        if st := self._status:
            lines.append(f"This NAC: firmware {escape(st.firmware_name or '?')}, "
                         + (f"recognised as {escape(st.firmware)}" if st.firmware not in ("", "unknown")
                            else "[yellow]not one this release supports[/]"))
        self.query_one("#ext-nac", Static).update("\n".join(lines))

    def _prompt(self, number: str) -> Text:
        assert self._release
        f, st = self._release.features[number], self._status
        text = Text(f.title)
        if st and number in st.installed:
            tag, commit = st.releases.get(number, ("", ""))
            text.append(" · installed" + ("" if st.installed[number] else ", switched off"), style="green")
            if commit != self._release.commit:
                text.append(f" from {tag or 'an unknown release'}", style="yellow")
        elif st and un.problems(self._release, number, st):
            text.append(" · can't be installed", style="dim")
        return text

    @on(SelectionList.SelectionHighlighted, "#ext-features")
    def _highlighted(self, event: SelectionList.SelectionHighlighted) -> None:
        if not self._release or event.selection.value not in self._release.features:
            return
        f = self._release.features[event.selection.value]
        lines = [f.info, f"Made for firmware {', '.join(f.firmware) or '?'}"]
        if self._status:
            lines += un.problems(self._release, f.number, self._status)
        self.query_one("#ext-detail", Static).update("\n".join(lines))

    @on(SelectionList.SelectedChanged, "#ext-features")
    def _selection_changed(self) -> None:
        self._update_buttons()

    # --- doing it ---------------------------------------------------------------------

    @on(Button.Pressed, "#ext-install")
    def _install_pressed(self) -> None:
        self._install(self._chosen())

    @on(Button.Pressed, "#ext-update")
    def _update_pressed(self) -> None:
        if self._status:
            self._install(sorted(self._status.installed))

    @work(exit_on_error=False, group="external-ask")
    async def _install(self, chosen: list[str]) -> None:
        release, status = self._release, self._status
        if not release or not status:
            return
        plan = un.plan_install(release, chosen, status)
        if plan.errors:
            self._say("[red]Nothing was installed. See below.[/]")
            for error in plan.errors:
                self._line(f"!! {error}")
            return
        answers = {}
        for n in plan.numbers:
            f = release.features[n]
            if f.ask:
                options = [(value, f"{value} = {text}") for value, text in f.answers]
                none = ("", f"No answer = {f.ask_enter or 'the default'}")
                # Installed: first, as every other answer replaces the user's settings
                options.insert(0 if n in status.installed else len(options), none)
                answer = await self.app.push_screen_wait(AskScreen(f"{f.title}\n\n{f.ask}", options))
                if answer is None:
                    self._say("Nothing was installed.")
                    return
                answers[n] = answer
        lines = [f"Install from {release.tag}, made by other people, as root:", ""]
        lines += [f"  {release.features[n].title}" + (" (installed from another release)" if n in plan.added else "")
                  + ("" if status.installed.get(n, True) else " - now switched off, this switches it on")
                  for n in plan.numbers]
        if not release.known:
            lines += ["", "Nobody checked this manager with this release."]
        lines += ["", "Keep the NAC switched on until it has finished."]
        if await self._confirmed("\n".join(lines), "Install"):
            self._run("unchained_install", release, plan.numbers, answers)

    async def _confirmed(self, message: str, action: str) -> bool:
        ok = await self.app.push_screen_wait(AskScreen(message, [("yes", action)])) == "yes"
        if not ok:
            self._say("Nothing was changed.")
        return ok

    @on(Button.Pressed, "#ext-remove")
    def _remove_pressed(self) -> None:
        self._remove()

    @work(exit_on_error=False, group="external-ask")
    async def _remove(self) -> None:
        release, status = self._release, self._status
        if not release or not status:
            return
        numbers = [n for n in self._chosen() if n in status.installed]
        lines = ["Remove from the NAC:", "", *(f"  {release.features[n].title}" for n in numbers)]
        newer = un.newer_installed(release, status, numbers)
        other = [n for n in numbers if n not in newer and status.releases.get(n, ("", ""))[1] != release.commit]
        if newer:
            tags = ", ".join(sorted(set(newer.values())))
            lines += ["", f"WARNING: {', '.join(newer)} came from a newer release ({tags}) than {release.tag}, which "
                          f"doesn't know all its parts and would leave some on the NAC. Cancel, open {tags} and "
                          "remove it with that."]
        if other:
            lines += ["", f"{', '.join(other)} came from another release than {release.tag}. "
                          "Its own release removes it more safely."]
        if await self._confirmed("\n".join(lines), "Remove"):
            self._run("unchained_remove", release, numbers)

    @on(Button.Pressed, "#ext-check")
    def _check_pressed(self) -> None:
        if self._release and self._status:
            self._run("unchained_check", self._release,
                      [n for n in self._chosen() if n not in self._status.installed])

    def _run(self, action: str, release: un.Release, numbers: list[str], answers: dict[str, str] | None = None) -> None:
        self._set_busy(True, job=True)
        self.query_one("#ext-log", RichLog).clear()
        self._run_action(action, release, numbers, answers or {})

    @work(thread=True, exit_on_error=False, group="external")
    def _run_action(self, action: str, release: un.Release, numbers: list[str], answers: dict[str, str]) -> None:
        call = self.app.call_from_thread
        try:
            entry = self.manager.run_action(action, source=str(release.path), features=numbers, answers=answers,
                                            log=lambda line: call(self._line, line),
                                            status=lambda text: call(self._say, escape(text)))
            ok, error = entry.status == ActionStatus.VERIFIED, entry.error or ""
        except Exception as e:  # e.g. the connection was lost: the page must stay usable
            ok, error = False, str(e)
        status = None
        try:
            status = un.read_status(self.manager.runner, release, self.manager.runner)
        except Exception:  # shown as "not known" below
            pass
        call(self._ran, action, release, status, ok, error)

    def _ran(self, action: str, release: un.Release, status: un.Status | None, ok: bool, error: str) -> None:
        self._show(release, status, "")
        if status is None:
            error = f"{error or 'It ended'}. The NAC's state isn't known now: open the release again."
        if error:
            self._say(f"[red]{escape(error)}[/]")
        elif action == "unchained_check":
            self._say("[green]Checked.[/] The lines above say what was found.")
        elif ok:
            self._say("[green]Done.[/] The NAC has to restart before it takes effect."
                      + (" Then choose it again and press Check removed." if action == "unchained_remove" else ""))

    @on(Button.Pressed, "#ext-reboot")
    def _reboot_pressed(self) -> None:
        self._reboot()

    @work(exit_on_error=False, group="external-ask")
    async def _reboot(self) -> None:
        if await self._confirmed("Restart the NAC now? SSH may take a few minutes to return.", "Restart"):
            self._set_busy(True)
            self._say("Restarting the NAC…")
            self._run_reboot()

    @work(thread=True, exit_on_error=False, group="external")
    def _run_reboot(self) -> None:
        try:
            error = self.manager.run_action("nac_reboot").error or ""
        except Exception as e:
            error = str(e)
        self.app.call_from_thread(self._rebooted, error)

    def _rebooted(self, error: str) -> None:
        self._status = None
        self._set_busy(False)
        self._say(f"[red]{escape(error)}[/]" if error else
                  "[green]The NAC is restarting.[/] Connect again from the Dashboard in a few minutes.")

    @on(Button.Pressed, "#ext-close")
    def action_close(self) -> None:
        if self._job:
            self._say("[yellow]Wait until the NAC has finished.[/]")
        else:
            self.dismiss(None)
