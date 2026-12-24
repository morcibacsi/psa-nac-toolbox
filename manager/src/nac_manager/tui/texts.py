"""Edit texts: find a text of the NAC's interface by what it says, and change it.

Opened from Tasks > Texts. The screen keeps a list of changes (nac_manager.texts.Rule)
and hands it to the texts_apply action, which makes the language files.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from rich.markup import escape
from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, Input, Label, OptionList, Select, SelectionList, Static
from textual.widgets.option_list import Option
from textual.widgets.selection_list import Selection

from nac_manager import texts as tx
from nac_manager.app import NACManager
from nac_manager.models import ActionStatus
from nac_manager.qm import Key, QmError, QmFile
from nac_manager.tui.worker_errors import WorkerErrorMixin

SHOWN = 100  # results in the list

# The screens here use CSS, not DEFAULT_CSS: the app's rules for every Horizontal,
# Input and Select (tui/app.py) would win over that, and push the buttons off the screen.


def _places(n: int) -> str:
    return "1 place" if n == 1 else f"{n} places"


class LeaveScreen(ModalScreen[bool]):
    """Close with changes that aren't on the NAC?"""
    AUTO_FOCUS = "#tx-stay"
    CSS = """
    LeaveScreen { align: center middle; }
    #tx-leave-box { width: 64; height: auto; padding: 1 2; border: thick $warning; background: $surface; }
    #tx-leave-box Horizontal { height: auto; margin-top: 1; }
    #tx-leave-box Button { margin-right: 2; }
    """

    def compose(self) -> ComposeResult:
        with Vertical(id="tx-leave-box"):
            yield Static("Your last changes aren't on the NAC yet. Close and lose them?")
            with Horizontal():
                yield Button("Close", id="tx-leave", variant="warning")
                yield Button("Keep editing", id="tx-stay")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "tx-leave")

    def key_escape(self) -> None:
        self.dismiss(False)


class PresetScreen(ModalScreen[list[tuple[str, str]] | None]):
    """The texts of a preset, a field each. Returns (original, new text) pairs."""
    BINDINGS = [Binding("escape", "cancel", show=False)]
    CSS = """
    PresetScreen { align: center middle; }
    #tx-preset-box { width: 84; max-width: 100%; height: auto; padding: 1 2; border: thick $primary; background: $surface; }
    #tx-preset-box Horizontal { height: auto; }
    #tx-preset-box Label { width: 30; }
    #tx-preset-warnings { height: auto; color: $warning; margin: 1 0; }
    #tx-preset-buttons Button { margin-right: 2; }
    """

    def __init__(self, preset: tx.Preset, values: list[tuple[str, str, str]]) -> None:
        super().__init__()
        self._preset, self._values = preset, values  # (label, original, text shown now)

    def compose(self) -> ComposeResult:
        with Vertical(id="tx-preset-box"):
            yield Static(f"[bold]{escape(self._preset.name)}[/]\n{escape(self._preset.help)}")
            for i, (label, original, now) in enumerate(self._values):
                with Horizontal():
                    yield Label(escape(f"{label} ({tx.to_line(original)})"))
                    yield Input(tx.to_line(now), id=f"tx-preset-{i}")
            yield Static("", id="tx-preset-warnings")
            with Horizontal(id="tx-preset-buttons"):
                yield Button("Change", id="tx-preset-ok", variant="primary")
                yield Button("Cancel", id="tx-preset-cancel")

    def _texts(self) -> list[str]:
        return [tx.from_line(self.query_one(f"#tx-preset-{i}", Input).value) for i in range(len(self._values))]

    def on_input_changed(self) -> None:
        lines, bad = [], False
        for (label, original, _), text in zip(self._values, self._texts()):
            if problem := tx.text_error(text):
                bad = True
                lines.append(f"{label}: {problem}")
            else:
                lines += [f"{label}: {w}" for w in tx.warnings(original, text)]
        self.query_one("#tx-preset-warnings", Static).update(escape("\n".join(lines)))
        self.query_one("#tx-preset-ok", Button).disabled = bad

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "tx-preset-ok":
            self.dismiss([(original, text) for (_, original, _), text in zip(self._values, self._texts())])
        else:
            self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)


class TextsEditor(WorkerErrorMixin, ModalScreen[None]):
    AUTO_FOCUS = "#tx-search"
    BINDINGS = [Binding("escape", "close", show=False)]
    CSS = """
    TextsEditor { align: center middle; }
    #tx-box { width: 96%; height: 96%; border: round $primary; background: $surface; padding: 0 1; }
    #tx-title { text-style: bold; color: $accent; }
    #tx-top { height: 3; }
    #tx-top Input { width: 1fr; }
    #tx-top Select { width: 30; }
    #tx-body { height: 2fr; align: left top; }
    #tx-left { width: 1fr; height: 1fr; }
    #tx-results { height: 1fr; }
    #tx-right { width: 1fr; height: 1fr; padding: 0 1; }
    #tx-original, #tx-where, #tx-found { height: auto; }
    #tx-where, #tx-found { color: $text-muted; }
    #tx-warnings { height: auto; color: $warning; }
    #tx-places { height: auto; max-height: 9; display: none; }
    #tx-right Checkbox { height: 1; border: none; padding: 0; background: transparent; }
    #tx-edit-buttons, #tx-buttons { height: auto; }
    #tx-changes { height: 1fr; min-height: 4; }
    #tx-changes-title { text-style: bold; color: $accent; }
    #tx-buttons Button, #tx-edit-buttons Button { margin-right: 1; }
    #tx-enabled { width: auto; }
    #tx-status { height: 2; }  /* fixed: the buttons above mustn't move */
    """

    def __init__(self, manager: NACManager) -> None:
        super().__init__()
        self.manager = manager
        self._sums: dict[str, str] = {}
        self._files: dict[str, QmFile] = {}
        self._rules: list[tx.Rule] = []
        self._saved: list[tx.Rule] = []
        self._status = tx.Status()
        self._lang = ""
        self._index: tx.Index | None = None
        self._hits: list[tx.Hit] = []
        self._hit: tx.Hit | None = None
        self._busy = False

    # --- layout ---------------------------------------------------------------------

    def compose(self) -> ComposeResult:
        with Vertical(id="tx-box"):
            yield Static("Edit texts", id="tx-title")
            with Horizontal(id="tx-top"):
                yield Input(placeholder="Search for a text as you see it on the NAC's screen", id="tx-search")
                yield Select([], prompt="Language", id="tx-language", disabled=True)
            with Horizontal(id="tx-body"):
                with Vertical(id="tx-left"):
                    yield Static("", id="tx-found")
                    yield OptionList(id="tx-results")
                with VerticalScroll(id="tx-right"):
                    yield Static("", id="tx-original")
                    yield Static("", id="tx-where")
                    yield Input(placeholder="New text", id="tx-new", disabled=True)
                    yield Static("", id="tx-warnings")
                    with Horizontal(id="tx-edit-buttons"):
                        yield Button("Change", id="tx-change", variant="primary", disabled=True)
                        for i, preset in enumerate(tx.PRESETS):
                            yield Button(f"{preset.name}…", id=f"tx-open-preset-{i}", disabled=True)
                    yield Checkbox("In every language (for names)", id="tx-all", disabled=True)
                    yield Checkbox("Only in some of the places", id="tx-some", disabled=True)
                    yield SelectionList[Key](id="tx-places")
            yield Static("My changes", id="tx-changes-title")
            yield OptionList(id="tx-changes")
            with Horizontal(id="tx-buttons"):
                yield Button("Put on the NAC", id="tx-apply", variant="success", disabled=True)
                yield Checkbox("Switched on", id="tx-enabled", disabled=True)
                yield Button("Undo this change", id="tx-undo", disabled=True)
                yield Button("Close", id="tx-close")
            yield Static("", id="tx-status")

    def on_mount(self) -> None:
        self._show_changes()
        if not self.manager.connected or self.manager.channel != "ssh":
            self._say("[yellow]Connect over SSH from the Dashboard first, then open this again.[/]")
            return
        self._set_busy(True)
        self._load(None)

    def _say(self, message: str) -> None:
        self.query_one("#tx-status", Static).update(message)
        if not self._index:   # why a search finds nothing yet, where one looks for the results
            self.query_one("#tx-found", Static).update(message)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        ready = bool(self._index) and not busy
        self.query_one("#tx-language", Select).disabled = not ready
        self.query_one("#tx-enabled", Checkbox).disabled = not ready
        for i in range(len(tx.PRESETS)):
            self.query_one(f"#tx-open-preset-{i}", Button).disabled = not ready
        self._update_buttons()

    @property
    def _dirty(self) -> bool:
        return (self._rules != self._saved
                or bool(self._index) and self.query_one("#tx-enabled", Checkbox).value != self._status.enabled)

    def _update_buttons(self) -> None:
        self.query_one("#tx-apply", Button).disabled = self._busy or not self._index or not self._dirty
        self.query_one("#tx-undo", Button).disabled = (
            self._busy or self.query_one("#tx-changes", OptionList).highlighted is None or not self._rules)
        self._check_text()

    # --- reading from the NAC ---------------------------------------------------------

    @work(thread=True, exit_on_error=False, group="texts-nac")
    def _load(self, lang: str | None) -> None:
        """The changes and the originals of *lang* (None: first time, the NAC's own language)."""
        call, runner = self.app.call_from_thread, self.manager.runner
        try:
            if lang is None:
                call(self._say, "Reading the texts from the NAC…")
                status = tx.parse_status(runner.run(tx.status_command(), timeout=15.0).stdout)
                rules = tx.read_rules(runner)
                sums = tx.read_originals(runner)
                lang = tx.parse_current_language(runner.run(tx.current_language_command(), timeout=10.0).stdout)
                lang = lang if lang in sums else min(sums)
                call(self._first_loaded, status, rules, sums)
            call(self._say, f"Reading the {tx.language_name(lang)} texts…")
            # the languages the changes were made in too: they say which places are meant
            wanted = [n for n in dict.fromkeys((lang, *(r.lang for r in self._rules)))
                      if n in self._sums and n not in self._files]
            files = {n: QmFile(d) for n, d in tx.fetch(runner, self._sums, wanted).items()}
        except Exception as e:  # reading must never take the UI down
            call(self._load_failed, str(e))
            return
        call(self._loaded, lang, files)

    def _first_loaded(self, status: tx.Status, rules: list[tx.Rule], sums: dict[str, str]) -> None:
        self._status, self._rules, self._saved, self._sums = status, list(rules), list(rules), sums
        self.query_one("#tx-enabled", Checkbox).value = status.enabled

    def _load_failed(self, error: str) -> None:
        self._set_busy(False)
        self._say(f"[red]{escape(error)}[/]")
        if self._lang:
            self.query_one("#tx-language", Select).value = self._lang

    def _loaded(self, lang: str, files: dict[str, QmFile]) -> None:
        self._files.update(files)
        self._lang = lang
        self._reindex()
        select = self.query_one("#tx-language", Select)
        with self.prevent(Select.Changed):
            select.set_options((tx.language_name(n), n) for n in sorted(self._sums, key=tx.language_name))
            select.value = lang
        self._set_busy(False)
        self._select(None)
        self._show_changes()
        self._search()
        self._say(f"Texts on the NAC: {escape(self._status.describe())}")

    def _reindex(self) -> None:
        known = [r for r in self._rules if r.lang in self._files]
        self._index = tx.Index(self._files[self._lang], tx.changes_for(self._lang, known, self._files.__getitem__))

    @on(Select.Changed, "#tx-language")
    def _language_changed(self, event: Select.Changed) -> None:
        if isinstance(event.value, str) and event.value != self._lang and not self._busy:
            self._set_busy(True)
            self._load(event.value)

    # --- searching -----------------------------------------------------------------------

    @on(Input.Changed, "#tx-search")
    def _search_changed(self) -> None:
        self._search()

    def _search(self) -> None:
        if not self._index:
            return
        query = self.query_one("#tx-search", Input).value
        self._hits = self._index.search(query, SHOWN + 1)
        more = len(self._hits) > SHOWN
        self._hits = self._hits[:SHOWN]
        found = self.query_one("#tx-found", Static)
        if not query.strip():
            found.update("")
        elif not self._hits:
            found.update("Nothing found. Text in pictures, and names of songs or places, can't be changed.")
        else:
            found.update(f"The first {SHOWN}: type more to narrow it down" if more else f"{len(self._hits)} found")
        listing = self.query_one("#tx-results", OptionList)
        listing.clear_options().add_options(Option(self._hit_line(hit)) for hit in self._hits)

    @staticmethod
    def _hit_line(hit: tx.Hit) -> Text:
        line = Text(tx.to_line(hit.original), overflow="ellipsis", no_wrap=True)
        if hit.shown != (hit.original,):
            line.append(" → " + " / ".join(tx.to_line(t) for t in hit.shown), style="green")
        line.append(f"  {_places(len(hit.places))}", style="dim")
        return line

    @on(OptionList.OptionHighlighted, "#tx-results")
    @on(OptionList.OptionSelected, "#tx-results")
    def _result_chosen(self, event: OptionList.OptionHighlighted | OptionList.OptionSelected) -> None:
        if event.option_index < len(self._hits):
            hit = self._hits[event.option_index]
            if hit != self._hit:
                self._select(hit)
            if isinstance(event, OptionList.OptionSelected):
                self.query_one("#tx-new", Input).focus()

    # --- one text ----------------------------------------------------------------------------

    def _rule_for(self, hit: tx.Hit) -> tx.Rule | None:
        """The change to start from: the last one made to this text in this language."""
        return next((r for r in reversed(self._rules) if (r.lang, r.find) == (self._lang, hit.original)), None)

    def _select(self, hit: tx.Hit | None) -> None:
        self._hit = hit
        rule = self._rule_for(hit) if hit else None
        new, places = self.query_one("#tx-new", Input), self.query_one("#tx-places", SelectionList)
        every, some = self.query_one("#tx-all", Checkbox), self.query_one("#tx-some", Checkbox)
        new.disabled = every.disabled = hit is None
        some.disabled = hit is None or len(hit.places) < 2
        places.clear_options()
        some.value = bool(rule and rule.only is not None)
        every.value = bool(rule and rule.all_languages)
        places.display = some.value
        if hit is None:
            self.query_one("#tx-original", Static).update("Search for a text, then choose it in the list.")
            self.query_one("#tx-where", Static).update("")
            new.value = ""
        else:
            self.query_one("#tx-original", Static).update(Text(tx.to_line(hit.original), style="bold"))
            self.query_one("#tx-where", Static).update(f"Used in {_places(len(hit.places))}: {hit.areas}")
            chosen = set(rule.only) if rule and rule.only is not None else set(hit.places)
            places.add_options(Selection(Text(tx.place(k)), k, k in chosen) for k in hit.places)
            new.value = tx.to_line(rule.text if rule else hit.shown[0])
        self._check_text()

    @on(Checkbox.Changed, "#tx-some")
    def _some_changed(self, event: Checkbox.Changed) -> None:
        self.query_one("#tx-places", SelectionList).display = event.value
        self._check_text()

    @on(Input.Changed, "#tx-new")
    @on(Checkbox.Changed, "#tx-all")
    @on(SelectionList.SelectedChanged, "#tx-places")
    def _edited(self) -> None:
        self._check_text()

    def _draft(self) -> tx.Rule | None:
        """The change as the fields have it, or None without a text chosen."""
        if not self._hit:
            return None
        only = None
        if self.query_one("#tx-some", Checkbox).value:
            chosen = set(self.query_one("#tx-places", SelectionList).selected)
            only = tuple(k for k in self._hit.places if k in chosen)
        return tx.Rule(self._lang, self._hit.original, tx.from_line(self.query_one("#tx-new", Input).value),
                       self.query_one("#tx-all", Checkbox).value, only)

    def _check_text(self) -> None:
        draft, button = self._draft(), self.query_one("#tx-change", Button)
        lines: list[str] = []
        usable = False
        if draft:
            problem = tx.text_error(draft.text) or ("choose at least one place" if draft.only == () else "")
            lines = [problem.capitalize()] if problem else tx.warnings(draft.find, draft.text)
            usable = (not problem and draft not in self._rules
                      and (draft.text != draft.find or draft.all_languages or self._rule_for(self._hit) is not None))
        button.disabled = self._busy or not usable
        self.query_one("#tx-warnings", Static).update(escape("\n".join(lines)))

    @on(Input.Submitted, "#tx-new")
    @on(Button.Pressed, "#tx-change")
    def _change(self) -> None:
        self._check_text()
        draft = self._draft()
        if draft and not self.query_one("#tx-change", Button).disabled:
            if draft.text == draft.find and not draft.all_languages:   # back to the original
                self._set_rules([r for r in self._rules if r.target != draft.target])
            else:
                self._set_rules(tx.put_rule(self._rules, draft))

    def _set_rules(self, rules: list[tx.Rule]) -> None:
        self._rules = rules
        self._reindex()
        self._show_changes()
        if self._hit:  # the same text, with what it shows now
            self._hit = self._index.hits.get(self._hit.original)
        highlighted = self.query_one("#tx-results", OptionList).highlighted
        with self.prevent(OptionList.OptionHighlighted):
            self._search()
            self.query_one("#tx-results", OptionList).highlighted = highlighted
        self._update_buttons()

    # --- my changes ----------------------------------------------------------------------------

    def _show_changes(self) -> None:
        listing = self.query_one("#tx-changes", OptionList)
        at = listing.highlighted
        lines = []
        for rule in self._rules:
            line = Text(tx.to_line(rule.find), no_wrap=True, overflow="ellipsis")
            line.append(" → ", style="dim")
            line.append(tx.to_line(rule.text), style="green")
            where = ["every language" if rule.all_languages else tx.language_name(rule.lang)]
            if rule.only is not None:
                where.append(f"only {_places(len(rule.only))}")
            if rule.lang in self._files and not tx.rule_places(rule, self._files[rule.lang]):
                where.append("not in this firmware")
            line.append(f"  {', '.join(where)}", style="dim")
            lines.append(Option(line))
        listing.clear_options().add_options(lines or [Option("None yet", disabled=True)])
        listing.highlighted = min(at or 0, len(self._rules) - 1) if self._rules else None
        count = f" ({len(self._rules)})" if self._rules else ""
        self.query_one("#tx-changes-title", Static).update(
            f"My changes{count}" + ("  [yellow]not on the NAC yet[/]" if self._rules != self._saved else ""))

    @on(OptionList.OptionHighlighted, "#tx-changes")
    def _change_highlighted(self) -> None:
        self._update_buttons()

    @on(Button.Pressed, "#tx-undo")
    def _undo(self) -> None:
        at = self.query_one("#tx-changes", OptionList).highlighted
        if at is not None and at < len(self._rules):
            self._set_rules(self._rules[:at] + self._rules[at + 1:])
            self._select(self._hit)

    # --- presets ----------------------------------------------------------------------------------

    def _open_preset(self, preset: tx.Preset) -> None:
        file, values = self._files[self._lang], []
        for label, key in preset.fields:
            original = tx.preset_original(file, key)
            if original:
                values.append((label, original, self._index.hits[original].shown[0]))
        if not values:
            self._say(f"[yellow]{escape(preset.name)}: this NAC's firmware doesn't have these texts.[/]")
            return

        def chosen(pairs: list[tuple[str, str]] | None) -> None:
            rules = list(self._rules)
            for original, text in pairs or []:
                rule = tx.Rule(self._lang, original, text, all_languages=True)
                rules = [r for r in rules if r.target != rule.target]
                if text != original:
                    rules.append(rule)
            if pairs is not None and rules != self._rules:
                self._set_rules(rules)
                self._select(self._hit)

        self.app.push_screen(PresetScreen(preset, values), chosen)

    # --- to the NAC ---------------------------------------------------------------------------------

    @on(Checkbox.Changed, "#tx-enabled")
    def _enabled_changed(self) -> None:
        self._update_buttons()

    @on(Button.Pressed, "#tx-apply")
    def _apply(self) -> None:
        self._set_busy(True)
        self._put(list(self._rules), self.query_one("#tx-enabled", Checkbox).value)

    @work(thread=True, exit_on_error=False, group="texts-nac")
    def _put(self, rules: list[tx.Rule], enabled: bool) -> None:
        call = self.app.call_from_thread
        try:
            entry = self.manager.run_action("texts_apply", rules=[r.to_json() for r in rules], enabled=enabled,
                                            status=lambda text: call(self._say, escape(text)))
            ok, error, state = entry.status == ActionStatus.VERIFIED, entry.error, entry.after_state
        except Exception as e:  # e.g. the connection was lost: the changes must stay on the screen
            ok, error, state = False, str(e), {}
        call(self._put_done, rules, enabled, ok, error, state)

    def _put_done(self, rules: list[tx.Rule], enabled: bool, ok: bool, error: str, state: dict[str, Any]) -> None:
        if not ok:
            self._set_busy(False)
            self._say(f"[red]{escape(error or 'it failed')}[/]")
            return
        self._saved = rules
        self._status = replace(self._status, installed=True, enabled=enabled, state=str(state.get("Texts", "")))
        self._show_changes()
        self._set_busy(False)
        if not enabled:
            message = "[green]Saved on the NAC.[/] Texts is switched off: tick Switched on, or use the NAC settings page."
        elif rules:
            message = "[green]On the NAC.[/] Your texts show after the NAC restarts (Tasks > System > Reboot the NAC)."
        else:
            message = "[green]No changes left.[/] The NAC's own texts are back after it restarts."
        if state.get("not in this firmware"):
            message += f" [yellow]Not in this firmware: {escape(state['not in this firmware'])}.[/]"
        if str(state.get("checked at boot", "")).startswith("NO"):
            message += f" [yellow]Boot hook: {escape(state['checked at boot'])}[/]"
        self._say(message)

    # --- closing ----------------------------------------------------------------------------------------

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id or ""
        if button_id.startswith("tx-open-preset-"):
            self._open_preset(tx.PRESETS[int(button_id.rsplit("-", 1)[1])])
        elif button_id == "tx-close":
            self.action_close()

    def action_close(self) -> None:
        if self._busy and self._index:
            self._say("[yellow]Wait until the NAC has the texts.[/]")
        elif self._dirty:
            self.app.push_screen(LeaveScreen(), lambda leave: self.dismiss(None) if leave else None)
        else:
            self.dismiss(None)
