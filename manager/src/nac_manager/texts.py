"""Texts: your own words in the NAC's interface (nac/apps/texts/, docs/guides/TEXTS.md).

The interface takes its words from one language file per language (see qm.py).
What is kept is a short list of rules, "show this instead of that". The manager
applies them to the NAC's own files and puts the results on the NAC, which
mounts them over the originals as it starts. The originals never change.

On the NAC:
    /Data/mnt-wt/custom/start.d/48-texts.sh       checks the set, switches it on and off
    /Data/mnt-wt/custom/etc/texts.conf            the switch (ENABLED)
    /Data/mnt-wt/custom/share/texts/settings      what the NAC settings page shows
    /Data/mnt-wt/custom/share/texts/nac-texts.service   the early start-up step
    /Data/mnt-wt/custom/texts/set/                the changed files, manifest, rules.json
    /etc/systemd/system/nac-texts.service         the step, once Texts was switched on
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import re
import tarfile
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nac_manager.qm import Key, QmError, QmFile
from nac_manager.shell.quoting import shell_quote

CUSTOM = "/Data/mnt-wt/custom"
START = f"{CUSTOM}/start.d/48-texts.sh"
CONF = f"{CUSTOM}/etc/texts.conf"
DESCRIPTION = f"{CUSTOM}/share/texts/settings"
UNIT_FILE = f"{CUSTOM}/share/texts/nac-texts.service"
DATA = f"{CUSTOM}/texts"
UPLOAD = f"{DATA}/upload.tar.gz"
LANGUAGE_DIR = "/mnt/mmc_ovip/media/datastore/ui/HMILanguages"
CACHE = Path.home() / ".nac-manager" / "languages"
RESERVE_KB = 10240  # left free on /Data/mnt-wt: the NAC writes there too
MAX_LENGTH = 1000

LANGUAGES = {
    "ar-AR": "Arabic", "bg-BG": "Bulgarian", "br-BR": "Portuguese (Brazil)", "cs-CS": "Czech",
    "da-DA": "Danish", "de-DE": "German", "el-EL": "Greek", "en-EN": "English", "es-ES": "Spanish",
    "et-ET": "Estonian", "fa-FA": "Persian", "fi-FI": "Finnish", "fr-FR": "French", "hr-HR": "Croatian",
    "hu-HU": "Hungarian", "il-IL": "Hebrew", "it-IT": "Italian", "ja-JA": "Japanese", "kr-KR": "Korean",
    "nl-NL": "Dutch", "no-NO": "Norwegian", "pl-PL": "Polish", "pt-PT": "Portuguese", "ro-RO": "Romanian",
    "ru-RU": "Russian", "sr-SR": "Serbian", "sv-SV": "Swedish", "tr-TR": "Turkish", "ua-UA": "Ukrainian",
    "vi-VI": "Vietnamese", "zh-ZH": "Chinese",
}
LANG = re.compile(r"[a-z]{2}-[A-Z]{2}")


class TextsError(RuntimeError):
    pass


def language_name(lang: str) -> str:
    return LANGUAGES.get(lang, lang)


# --- one line of text --------------------------------------------------------------

def to_line(text: str) -> str:
    """A text on one line, for lists and input fields."""
    return text.replace("\n", "⏎")


def from_line(text: str) -> str:
    return text.replace("⏎", "\n").replace("\\n", "\n")


# --- rules -------------------------------------------------------------------------

@dataclass(frozen=True)
class Rule:
    """Show *text* where language *lang* originally has *find*.

    *all_languages*: at the same places in every language, else only in *lang*.
    *only*: just these places, else every place with that text."""
    lang: str
    find: str
    text: str
    all_languages: bool = False
    only: tuple[Key, ...] | None = None

    @property
    def target(self) -> tuple[str, str]:
        """The text it is about. One change per text: another choice of places replaces it."""
        return self.lang, self.find

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {"lang": self.lang, "find": self.find, "text": self.text,
                                "all_languages": self.all_languages}
        if self.only is not None:
            data["only"] = [list(k) for k in self.only]
        return data

    @classmethod
    def from_json(cls, data: Any) -> Rule:
        try:
            only = data.get("only")
            rule = cls(data["lang"], data["find"], data["text"], bool(data.get("all_languages", False)),
                       None if only is None else tuple((str(c), str(s), str(m)) for c, s, m in only))
        except (AttributeError, KeyError, TypeError, ValueError) as e:
            raise TextsError(f"a damaged list of changes ({e})") from e
        if not (isinstance(rule.lang, str) and LANG.fullmatch(rule.lang)
                and isinstance(rule.find, str) and isinstance(rule.text, str)):
            raise TextsError("a damaged list of changes")
        if problem := text_error(rule.text):
            raise TextsError(f"{to_line(rule.find)}: {problem}")
        return rule


def put_rule(rules: Iterable[Rule], rule: Rule) -> list[Rule]:
    """*rules* with *rule* added, in place of an earlier one for the same text."""
    return [r for r in rules if r.target != rule.target] + [rule]


def dump_rules(rules: Iterable[Rule]) -> bytes:
    return (json.dumps({"version": 1, "rules": [r.to_json() for r in rules]}, ensure_ascii=False, indent=1)
            + "\n").encode()


def load_rules(data: bytes | str) -> list[Rule]:
    try:
        doc = json.loads(data)
        if doc["version"] != 1:
            raise TextsError("the changes on the NAC are from a newer manager: update this one")
        return [Rule.from_json(r) for r in doc["rules"]]
    except (ValueError, KeyError, TypeError) as e:
        raise TextsError(f"the list of changes on the NAC is damaged ({e})") from e


# --- checks of a new text ------------------------------------------------------------

_PLACE = re.compile(r"%(?:L?[0-9]{1,2}|n)")
_TAG = re.compile(r"</?[A-Za-z][^<>]*>")


def text_error(text: str) -> str:
    """Why *text* can't be used ("" = it can)."""
    if not text.strip():
        return "the new text is empty"
    if len(text) > MAX_LENGTH:
        return f"longer than {MAX_LENGTH} characters"
    if any(unicodedata.category(c) in ("Cc", "Cs") and c != "\n" for c in text):
        return "it has a character that can't be shown"
    return ""


def warnings(old: str, new: str) -> list[str]:
    """What may go wrong with *new* in place of *old*. None of it stops you."""
    out = []
    was, now = Counter(_PLACE.findall(old)), Counter(_PLACE.findall(new))
    for name in was - now:
        out.append(f"{name} is missing: the NAC puts a value there, which won't show")
    for name in now - was:
        out.append(f"{name} is extra: the NAC has no value for it")
    for name in Counter(_TAG.findall(old)) - Counter(_TAG.findall(new)):
        out.append(f"{name} is missing: it formats the text")
    if "<" in new and "<" not in old:
        out.append("< may be read as formatting")
    if len(new) > max(len(old) * 1.3, len(old) + 3):
        out.append(f"Longer than the original ({len(new)} characters instead of {len(old)}): it may be cut off")
    if new.count("\n") > old.count("\n"):
        out.append("More lines than the original: they may not fit")
    if any(ord(c) > 0xFFFF or 0x2600 <= ord(c) <= 0x27BF for c in new):
        out.append("Emoji may show as an empty box")
    return out


# --- searching -------------------------------------------------------------------------

def _plain(text: str) -> str:
    """For comparing: no case, no accents, single spaces."""
    text = unicodedata.normalize("NFKD", text.casefold())
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


def area(key: Key) -> str:
    """The part of the interface a text is in: CLIMATE_2257 is Climate."""
    return key[0].split("_")[0].capitalize()


def place(key: Key) -> str:
    """A readable name for one place: "Climate: RadioButton FRAGRANCE 1"."""
    source = re.sub(r"^[A-Za-z]+_[0-9]+_", "", key[1]).replace("_", " ")
    return f"{area(key)}: {source}" + (f" ({key[2]})" if key[2] else "")


@dataclass(frozen=True)
class Hit:
    original: str
    shown: tuple[str, ...]  # what those places show with the changes
    places: tuple[Key, ...]

    @property
    def areas(self) -> str:
        return ", ".join(sorted({area(k) for k in self.places}))


def changes_for(lang: str, rules: Iterable[Rule], file_of: Callable[[str], QmFile]) -> dict[Key, str]:
    """{key: new text} for language *lang*. A rule for this language beats one for
    all, and one for some places beats one for every place."""
    out: dict[Key, str] = {}
    target = file_of(lang).keys
    for rule in sorted(rules, key=lambda r: (not r.all_languages, r.only is not None)):
        if rule.all_languages or rule.lang == lang:
            out.update((key, rule.text) for key in rule_places(rule, file_of(rule.lang)) if key in target)
    return out


def rule_places(rule: Rule, base: QmFile) -> list[Key]:
    """Where the rule applies, by the originals of its own language."""
    only = None if rule.only is None else set(rule.only)
    return [e.key for e in base.entries if e.text == rule.find and (only is None or e.key in only)]


class Index:
    """The texts of one language, grouped by what they say."""

    def __init__(self, file: QmFile, changes: Mapping[Key, str]) -> None:
        self.file = file
        groups: dict[str, list[Key]] = {}
        for e in file.entries:
            if e.text.strip():
                groups.setdefault(e.text, []).append(e.key)
        self.hits = {}
        for text, keys in groups.items():
            shown = tuple(dict.fromkeys(changes.get(k, text) for k in keys))
            self.hits[text] = Hit(text, shown, tuple(keys))
        self._plain = {text: tuple({_plain(t) for t in (text, *hit.shown)}) for text, hit in self.hits.items()}

    def search(self, query: str, limit: int = 200) -> list[Hit]:
        """The texts with every word of *query*, by the original or the changed
        text: exact ones first, then those starting with it, then the shortest."""
        want = _plain(query)
        if not want:
            return []
        words, found = want.split(), []
        for text, variants in self._plain.items():
            matching = [v for v in variants if all(w in v for w in words)]
            if matching:
                rank = (*min((v != want, not v.startswith(want), len(v)) for v in matching), -len(self.hits[text].places))
                found.append((rank, text))
        return [self.hits[text] for _, text in sorted(found)[:limit]]


# --- presets ------------------------------------------------------------------------------

@dataclass(frozen=True)
class Preset:
    """Texts that belong together, found by one of their keys (the same in every firmware)."""
    name: str
    help: str
    fields: tuple[tuple[str, Key], ...]


PRESETS = (
    Preset("Scent names", "The three scents of the air freshener, in every language", tuple(
        (f"Scent {n}", ("CLIMATE_2257", f"climate_{2116 + n}_RadioButton_FRAGRANCE_{n}", "")) for n in (1, 2, 3))),
)


def preset_original(file: QmFile, key: Key) -> str | None:
    """The original text behind a preset's field; the comment isn't compared."""
    return next((e.text for e in file.entries if e.key[:2] == key[:2]), None)


# --- the set that goes on the NAC -------------------------------------------------------------

@dataclass
class TextSet:
    files: dict[str, bytes] = field(default_factory=dict)  # language -> changed .qm
    manifest: bytes = b""
    rules: bytes = b""
    changed: int = 0        # texts changed, over all languages
    unused: list[Rule] = field(default_factory=list)  # their text isn't in this firmware

    def archive(self) -> bytes:
        members = {f"{lang}.qm": data for lang, data in sorted(self.files.items())}
        members |= {"rules.json": self.rules, "manifest": self.manifest}
        out = io.BytesIO()
        with gzip.GzipFile(fileobj=out, mode="wb", compresslevel=6, mtime=0) as gz, \
                tarfile.open(fileobj=gz, mode="w", format=tarfile.USTAR_FORMAT) as tar:
            for name, data in members.items():
                info = tarfile.TarInfo(name)
                info.size, info.mode = len(data), 0o644
                tar.addfile(info, io.BytesIO(data))
        return out.getvalue()

    @property
    def size_kb(self) -> int:
        return sum(len(d) for d in self.files.values()) // 1024 + 1


def needed_languages(rules: Iterable[Rule], available: Iterable[str]) -> list[str]:
    rules = list(rules)
    if any(r.all_languages for r in rules):
        return sorted(available)
    return sorted({r.lang for r in rules} & set(available))


def build_set(rules: Iterable[Rule], originals: Mapping[str, bytes]) -> TextSet:
    """Apply *rules* to the original language files (language -> .qm)."""
    rules = list(rules)
    files: dict[str, QmFile] = {}

    def file_of(lang: str) -> QmFile:
        if lang not in files:
            files[lang] = QmFile(originals[lang])
        return files[lang]

    known = [r for r in rules if r.lang in originals]
    out = TextSet(rules=dump_rules(rules))
    out.unused = [r for r in rules if r.lang not in originals or not rule_places(r, file_of(r.lang))]
    lines = ["# nac-texts 1: language, size and SHA-256 of the original, then of the changed file"]
    for lang in sorted(originals):
        try:
            changes = changes_for(lang, known, file_of)
            changes = {k: t for k, t in changes.items() if file_of(lang).keys[k] != t}
            if not changes:
                continue
            old, new = originals[lang], file_of(lang).build(changes)
        except QmError as e:
            raise TextsError(f"{language_name(lang)}: {e}") from e
        out.files[lang] = new
        out.changed += len(changes)
        lines.append(" ".join((lang, str(len(old)), hashlib.sha256(old).hexdigest(),
                               str(len(new)), hashlib.sha256(new).hexdigest())))
    out.manifest = ("\n".join(lines) + "\n").encode()
    return out


# --- the settings file -----------------------------------------------------------------------------

def render_conf(enabled: bool) -> bytes:
    return ("# Texts: your own words in the NAC's interface. The changed texts are made and put\n"
            "# on the NAC by nac-uart-manager (Tasks > Texts > Edit texts).\n"
            "# Written by nac-uart-manager or the NAC settings page; edits by hand are fine.\n"
            "\n"
            f"ENABLED={int(enabled)}          # 1 = show them (from the next restart of the NAC)\n").encode()


def parse_conf(text: str) -> bool:
    found = re.findall(r"^[ \t]*ENABLED[ \t]*=[ \t]*([01])", text, re.MULTILINE)
    return bool(found) and found[-1] == "1"


# --- commands run on the NAC -----------------------------------------------------------------------

@dataclass
class Status:
    installed: bool = False
    enabled: bool = False
    languages: int = 0      # changed language files in the set
    mounted: int = 0        # of them in use since this start
    state: str = ""

    def describe(self) -> str:
        return self.state if self.installed else "not installed"


def status_command() -> str:
    s = shell_quote(START)
    return f"if [ -f {s} ]; then sh {s} --status; else echo TX_NOT_INSTALLED; fi"


def parse_status(output: str) -> Status:
    values = dict(line.strip().split("=", 1) for line in output.splitlines() if line.startswith("TX_") and "=" in line)
    count = {k: int(v) if (v := values.get(k, "")).isdigit() else 0 for k in ("TX_LANGUAGES", "TX_MOUNTED")}
    return Status(installed="TX_ENABLED" in values, enabled=values.get("TX_ENABLED") == "1",
                  languages=count["TX_LANGUAGES"], mounted=count["TX_MOUNTED"], state=values.get("TX_STATE", ""))


def _on_originals(body: str) -> str:
    """Run *body* in a view of the language folder without what is mounted over its
    files (a bind mount doesn't take those along)."""
    return ("O=/run/nac-texts-pc.$$; mkdir -p $O && "
            f"if mount --bind {LANGUAGE_DIR} $O; then (cd $O && {body}); r=$?; umount $O || umount -l $O; "
            "else r=1; fi; rmdir $O; (exit $r)")


def originals_command() -> str:
    """Prints "<sha256>  xx-XX.qm" for every original language file."""
    return _on_originals("sha256sum ??-??.qm")


def parse_originals(output: str) -> dict[str, str]:
    return {m[2]: m[1] for m in re.finditer(r"^([0-9a-f]{64})  ([a-z]{2}-[A-Z]{2})\.qm\s*$", output, re.MULTILINE)}


def fetch_command(langs: Iterable[str]) -> str:
    """Writes a .tar.gz with the originals of *langs* to stdout."""
    return _on_originals("tar -czf - " + " ".join(f"{lang}.qm" for lang in langs))


def current_language_command() -> str:
    """Prints the language file the interface has open."""
    return ("grep -o 'HMILanguages/[a-z][a-z]-[A-Z][A-Z]' "
            "/proc/$(pidof UIFwkMasterProcess | cut -d' ' -f1)/maps 2>/dev/null | sort -u")


def parse_current_language(output: str) -> str:
    """English is open too as the fallback, so any other one is the chosen one."""
    langs = re.findall(r"HMILanguages/([a-z]{2}-[A-Z]{2})", output)
    return next((lang for lang in langs if lang != "en-EN"), "en-EN")


def read_rules(runner: Any) -> list[Rule]:
    path = shell_quote(f"{DATA}/set/rules.json")
    out = runner.run(f"if [ -f {path} ]; then echo TX_RULES; cat {path}; else echo TX_NO_RULES; fi", timeout=15.0).stdout
    # not splitlines(): that also splits at characters a text may have, such as U+2028
    lines = out.replace("\r\n", "\n").split("\n")
    if "TX_NO_RULES" in lines:
        return []
    if "TX_RULES" not in lines:
        raise TextsError("the NAC didn't answer")
    return load_rules("\n".join(lines[lines.index("TX_RULES") + 1:]))


def read_originals(runner: Any) -> dict[str, str]:
    """{language: SHA-256} of the NAC's own language files."""
    sums = parse_originals(runner.run(originals_command(), timeout=60.0).stdout)
    if not sums:
        raise TextsError(f"no language files found on the NAC ({LANGUAGE_DIR})")
    return sums


def fetch(runner: Any, sums: Mapping[str, str], langs: Iterable[str], cache: Path | None = None) -> dict[str, bytes]:
    """The originals of *langs*, from this PC's cache or the NAC, checked by SHA-256."""
    cache = cache or CACHE
    out: dict[str, bytes] = {}
    missing = []
    for lang in langs:
        try:
            data = (cache / f"{sums[lang]}.qm").read_bytes()
        except OSError:
            data = b""
        if hashlib.sha256(data).hexdigest() == sums[lang]:
            out[lang] = data
        else:
            missing.append(lang)
    if not missing:
        return out
    try:
        with tarfile.open(fileobj=io.BytesIO(runner.download(fetch_command(missing))), mode="r:gz") as tar:
            for lang in missing:
                member = tar.extractfile(f"{lang}.qm")
                out[lang] = member.read() if member else b""
    except (tarfile.TarError, EOFError, KeyError, OSError) as e:
        raise TextsError(f"the language files didn't arrive intact ({e})") from e
    for lang in missing:
        if hashlib.sha256(out[lang]).hexdigest() != sums[lang]:
            raise TextsError(f"{language_name(lang)}: the language file didn't arrive intact")
        try:
            cache.mkdir(parents=True, exist_ok=True)
            tmp = cache / f"{sums[lang]}.tmp"
            tmp.write_bytes(out[lang])
            tmp.replace(cache / f"{sums[lang]}.qm")
        except OSError:
            pass  # only a cache
    return out
