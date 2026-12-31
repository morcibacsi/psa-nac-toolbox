"""Host-only Tasks entry: prepare a PC-free NAC setup pen drive.

The actual envelope builder lives in nac_manager.setup_usb. This module gives
the Tasks tab a normal action with typed parameters: tick which apps to put
in the bundle, optionally opt in to configuring each app's settings, choose
the destination drive/folder, then Review/Run writes nac-setup/ there.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from nac_manager import aafs as af
from nac_manager import aatemp as at
from nac_manager import aanav as an
from nac_manager import aawifi as aw
from nac_manager import topswipe as ts
from nac_manager import usbupdate as uu
from nac_manager.actions.base import Action, ActionParam, ActionPlan
from nac_manager.actions.registry import register
from nac_manager.models import ActionStatus, DangerLevel, JournalEntry, Reversibility
from nac_manager.setup_usb import SetupError, prepare_usb, render_profile, resolve_apps

SETUP_TASK = "setup_usb_prepare"
SETUP_APPS: tuple[str, ...] = tuple(app for app in uu.APPS if app != uu.ME)
SETTING_PARAMS: dict[str, list[ActionParam]] = {}
_SETTING_KEYS: dict[str, str] = {}


def _setting_param(app: str, key: str, description: str, current: Any,
                   choices: tuple[str, ...] = ()) -> ActionParam:
    name = f"set_{app}_{key.lower()}"
    _SETTING_KEYS[name] = key
    if choices:
        param = ActionParam(name, description, type="str", required=False,
                            default=str(current), choices=list(choices))
    elif isinstance(current, bool) or (isinstance(current, int) and current in (0, 1) and key in _BINARY_KEYS):
        param = ActionParam(name, description, type="bool", required=False, default=bool(current))
    elif isinstance(current, int):
        param = ActionParam(name, description, type="int", required=False, default=current)
    else:
        param = ActionParam(name, description, type="str", required=False, default=str(current))
    param.group = app
    return param


_BINARY_KEYS = {
    "ENABLED", "INVERT", "START", "TURN_IMAGE", "STREET_MAP", "LANES", "LANE_TEXT",
    "TRACK_PROJECTION", "LANE_TEST", "LOG", "WIRELESS", "CLIENT_OFF", "RESCUE", "FULLSCREEN",
    "FAHRENHEIT", "PHONE", "SYSLOG",
}

# App service has two small settings and no Python settings class.
_SETTING_PARAMS: dict[str, list[ActionParam]] = {
    "appserver": [_setting_param("appserver", "PHONE", "App service — allow opening the page from a phone", False),
                  _setting_param("appserver", "SYSLOG", "App service — record the NAC's system log", False)],
    "speedlimit": [
        _setting_param("speedlimit", "ENABLED", "Speed limits — send map limits to the cluster", False),
        _setting_param("speedlimit", "LOG", "Speed limits — write position and limits to the log", False),
    ],
    "texts": [
        _setting_param("texts", "ENABLED", "Texts — show your own texts (chosen in the manager later)", False),
    ],
    "updateunlock": [
        _setting_param("updateunlock", "ENABLED", "Update unlock — arm the firmware-update helper at boot", False),
    ],
}
ts_defaults = ts.TopswipeSettings()
_SETTING_PARAMS["topswipe"] = [
    _setting_param("topswipe", spec.key, f"Swipe volume — {spec.label}", getattr(ts_defaults, spec.key), spec.choices)
    for spec in ts.SETTINGS
]
aw_defaults = aw.AawifiSettings()
_SETTING_PARAMS["aawifi"] = [
    _setting_param("aawifi", key, f"Wireless Android Auto — {aw.HELP[key]}", getattr(aw_defaults, key))
    for key in aw.KEYS
]
af_defaults = af.AafsSettings()
_SETTING_PARAMS["aafs"] = [
    _setting_param("aafs", key, f"Android Auto full screen — {af.HELP[key]}", getattr(af_defaults, key))
    for key in af.KEYS
]
at_defaults = at.AatempSettings()
_SETTING_PARAMS["aatemp"] = [
    _setting_param("aatemp", key, f"Outside temperature in Android Auto — {at.HELP[key]}", getattr(at_defaults, key))
    for key in at.KEYS
]
an_defaults = an.AanavSettings()
_SETTING_PARAMS["aanav"] = [
    _setting_param("aanav", key, f"Android Auto turns — {an.HELP.get(key, key)}", getattr(an_defaults, key))
    for key in (*an.SWITCHES, *an.NUMBERS)
]
_SETTING_PARAMS["aanav"].append(_setting_param(
    "aanav", "MAP", "Android Auto turns — street-name replacements (from>to, space separated)",
    an.map_to_text(an_defaults.MAP)))
SETTING_PARAMS.update({app: _SETTING_PARAMS[app] for app in SETUP_APPS if app in _SETTING_PARAMS})


def _build_params() -> list[ActionParam]:
    params = [
        ActionParam("dest", "FAT32 drive or folder to write nac-setup/ into", type="folder"),
        ActionParam("force", "Replace an existing nac-setup folder on the drive", type="bool",
                    required=False, default=False),
    ]
    for app in SETUP_APPS:
        name = uu.APP_NAMES.get(app, app)
        params.append(ActionParam(f"include_{app}", f"Include {name}", type="bool", required=False, default=True,
                                  group=app))
        if app not in SETTING_PARAMS:
            continue
        params.append(ActionParam(f"configure_{app}", f"Apply the chosen {name} settings after install",
                                  type="bool", required=False, default=False, group=app))
        params.extend(SETTING_PARAMS[app])
    return params


PARAMS = _build_params()


def setup_group_title(app: str, values: dict[str, Any]) -> str:
    """Collapsed-section heading stays useful while choosing apps."""
    name = uu.APP_NAMES.get(app, app)
    if not values.get(f"include_{app}", True):
        return f"{name} — not included"
    if values.get(f"configure_{app}", False):
        return f"{name} — included, settings selected"
    return f"{name} — included, package defaults"


def requested_apps(values: dict[str, Any]) -> list[str]:
    return [app for app in SETUP_APPS if bool(values.get(f"include_{app}"))]


def setup_profile(values: dict[str, Any]) -> dict[str, dict[str, Any]]:
    profile: dict[str, dict[str, Any]] = {}
    for app in SETUP_APPS:
        if not bool(values.get(f"configure_{app}")):
            continue
        selected = {}
        for param in SETTING_PARAMS.get(app, []):
            key = _SETTING_KEYS[param.name]
            value = values.get(param.name, param.default)
            if value is None:
                value = param.default
            selected[key] = value
        profile[app] = selected
    return profile


def validate_setup_values(values: dict[str, Any]) -> dict[str, str]:
    """Form validation (also used by the action's precondition check)."""
    errors: dict[str, str] = {}
    requested = requested_apps(values)
    included = set(resolve_apps(requested))
    for app in SETUP_APPS:
        if values.get(f"configure_{app}") and app not in included:
            errors[f"configure_{app}"] = f"Include {uu.APP_NAMES.get(app, app)} to apply its settings"
    profile = setup_profile(values)
    for app, selected in profile.items():
        try:
            render_profile({app: selected})
        except SetupError as exc:
            errors[f"configure_{app}"] = str(exc)
    dest = str(values.get("dest") or "").strip().strip('"')
    if dest:
        try:
            final = Path(dest).expanduser() / "nac-setup"
            if final.exists() and not values.get("force"):
                errors["force"] = "nac-setup already exists here; tick Replace to overwrite it"
        except OSError as exc:
            errors["dest"] = f"cannot check this folder: {exc}"
    return errors


def describe_setup_values(values: dict[str, Any]) -> str:
    requested = requested_apps(values)
    apps = resolve_apps(requested)
    lines = ["Apps to install: " + (", ".join(uu.APP_NAMES.get(app, app) for app in apps) or "none (updater only)")]
    if len(apps) > len(requested):
        lines.append("Dependencies needed by the selected apps are included automatically.")
    profile = setup_profile(values)
    if profile:
        patches = render_profile(profile)
        lines.append("Settings applied after install:")
        for app in sorted(profile):
            rel = next(key for key in patches if key.endswith(f"/{app}.conf"))
            text = patches[rel].decode("utf-8", "replace").strip().replace("\n", ", ")
            if len(text) > 360:
                text = text[:357] + "…"
            lines.append(f"  {uu.APP_NAMES.get(app, app)}: {text}")
    else:
        lines.append("Settings: package defaults only; existing settings on the NAC are kept.")
    dest = str(values.get("dest") or "").strip().strip('"')
    if dest:
        lines.append(f"Write to: {Path(dest).expanduser() / 'nac-setup'}")
    return "\n".join(lines)


def setup_success_hint(values: dict[str, Any]) -> str:
    dest = Path(str(values.get("dest") or "").strip().strip('"')).expanduser()
    return (f"Setup envelope written to {dest / 'nac-setup'}. Eject the drive, plug in the ESP32 "
            "until its LED is solid cyan, remove it, then insert this drive.")


@register
class PrepareSetupUSB(Action):
    id = SETUP_TASK
    name = "Prepare PC-free setup USB"
    description = ("Build a nac-setup envelope on a mounted FAT32 drive: the permanent USB updater, "
                   "selected apps and optional predefined settings. Runs on this PC and needs no NAC "
                   "connection. The ESP32 delivers the loader; the pen drive does the install.")
    category = "Custom"
    danger = DangerLevel.LOW
    reversibility = Reversibility.PARTIAL
    needs_console = False
    params = PARAMS

    def check(self, **kwargs: Any) -> list[str]:
        return list(validate_setup_values(kwargs).values())

    def plan(self, **kwargs: Any) -> ActionPlan:
        dest = Path(str(kwargs.get("dest") or "").strip().strip('"')).expanduser() / "nac-setup"
        requested = requested_apps(kwargs)
        apps = resolve_apps(requested)
        profile = setup_profile(kwargs)
        description = (
            f"Write a setup envelope to {dest} with "
            f"{', '.join(uu.APP_NAMES.get(app, app) for app in apps) or 'the updater only'}"
            + (f"; settings for {', '.join(uu.APP_NAMES.get(app, app) for app in sorted(profile))}" if profile else
               "; package-default settings")
        )
        warnings = [
            "The drive is trusted root input: the NAC will run the apps from this bundle. "
            "Settings you opted in to change override those keys; other settings are kept."
        ]
        return ActionPlan(
            host_commands=[
                f"build nac-setup/setup.tar.gz ({', '.join(apps) or 'updater only'})",
                f"verify SHA-256 and write {dest / 'FORMAT'}, {dest / 'SHA256'}, {dest / 'setup.tar.gz'}",
            ] + [f"settings: {app}.{key}={value}" for app, values in sorted(profile.items())
                 for key, value in values.items()],
            warnings=warnings,
            description=description,
        )

    def apply(self, journal: JournalEntry, **kwargs: Any) -> JournalEntry:
        start = time.time()
        journal.status = ActionStatus.RUNNING
        try:
            dest = Path(str(kwargs["dest"]).strip().strip('"')).expanduser()
            profile = setup_profile(kwargs)
            result = prepare_usb(
                dest,
                apps=requested_apps(kwargs),
                profile=profile,
                force=bool(kwargs.get("force", False)),
            )
        except (OSError, SetupError, ValueError) as exc:
            journal.status = ActionStatus.FAILED
            journal.error = str(exc)
            journal.duration = time.time() - start
            return journal
        journal.after_state = {
            "envelope": str(result.envelope),
            "SHA-256": result.sha256,
            "package version": result.version,
            "apps": ", ".join(uu.APP_NAMES.get(app, app) for app in result.apps) or "(updater only)",
            "settings files": ", ".join(result.profile_files) or "(defaults)",
            "next": "Eject the drive. Plug in the ESP32 until the LED is solid cyan, remove it, "
                    "then insert this drive.",
        }
        journal.resources["envelope"] = str(result.envelope)
        journal.status = ActionStatus.VERIFIED
        journal.duration = time.time() - start
        return journal
