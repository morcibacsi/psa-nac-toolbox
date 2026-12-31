"""Dump the NAC for the PSA NAC Emulator (see nac_manager.emulator_dump)."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from nac_manager.actions.base import Action, ActionParam, ActionPlan
from nac_manager.actions.registry import register
from nac_manager.backup import DEFAULT_BACKUP_DIR, BackupCancelled
from nac_manager.emulator_dump import EXTRAS, MAPS, NEEDED, dump_to_pc, dump_to_usb
from nac_manager.models import ActionStatus, DangerLevel, JournalEntry, Reversibility
from nac_manager.nac_ssh import DEFAULT_PORT, NacSsh, SshError
from nac_manager.shell.quoting import validate_ip

TO_PC = "pc"

PARAMS = [
    ActionParam("nac_ip", "NAC IP address", type="ip"),
    ActionParam("ssh_port", "SSH port", type="int", required=False, default=DEFAULT_PORT),
    # The USB drives on the NAC are added when the task is opened (Task.load_options)
    ActionParam("dest", "Save to", default=TO_PC, options=[(TO_PC, "This PC")]),
    ActionParam("pc_folder", "Folder on this PC (empty: the manager's backups)", type="folder",
                required=False, default=""),
    ActionParam("extras", "Also what the emulator doesn't read (~1.1 GB)", type="bool", required=False,
                default=False),
    ActionParam("maps", "Also the maps partition (~26 GB, hours)", type="bool", required=False, default=False),
    ActionParam("resume", "Continue an unfinished dump, if there is one", type="bool", required=False,
                default=True),
]


@register
class EmulatorDump(Action):
    id = "emulator_dump"
    name = "Dump for the emulator"
    description = "Copy the NAC's system in the format of the PSA NAC Emulator, to this PC or a USB drive (needs SSH)"
    category = "diagnostics"
    danger = DangerLevel.SAFE
    reversibility = Reversibility.READ_ONLY
    needs_console = False  # SSH only
    interactive = True
    params = PARAMS

    def check(self, **kwargs: Any) -> list[str]:
        try:
            validate_ip(kwargs.get("nac_ip", ""))
        except ValueError:
            return ["NAC IP missing or invalid"]
        return []

    def plan(self, **kwargs: Any) -> ActionPlan:
        dest = kwargs.get("dest") or TO_PC
        to_usb = dest != TO_PC
        devices = [*NEEDED, *(("mmcblk1 (first 16 MiB)", *EXTRAS) if kwargs.get("extras") else ()),
                   *((MAPS,) if kwargs.get("maps") else ())]
        parent = dest if to_usb else kwargs.get("pc_folder") or DEFAULT_BACKUP_DIR
        warnings = ["Keep the NAC on until the dump ends. The dump holds personal data (contacts, Wi-Fi keys, "
                    "the car's identity): don't share it."]
        if to_usb:
            warnings.append("The USB drive is made writable for the dump and read-only again at the end. "
                            "Remove it only after Done.")
        return ActionPlan(
            nac_commands=[
                "tar -cf - -C / bin boot etc home lib sbin usr var Data/mnt-wt opt/... | tee system.tar | md5sum",
                "per device, in pieces of 256 MiB: dd bs=1048576 count=256 < /dev/<device> | tee <piece> | md5sum",
                *(["mount -o remount,rw <drive>; ...; read back with md5sum; mount -o remount,ro <drive>"]
                  if to_usb else []),
            ],
            host_commands=[
                f"ssh -p {kwargs.get('ssh_port', DEFAULT_PORT)} root@{kwargs.get('nac_ip', '?')}",
                f"devices: {', '.join(devices)}",
                f"save to {parent}/nac-dump-<date>-<time>/  (MD5SUMS, system.tar, <device>.part0000, ...)",
            ],
            warnings=warnings,
            description="Read-only: the NAC's storage isn't changed",
        )

    def apply(self, journal: JournalEntry, **kwargs: Any) -> JournalEntry:
        dest = kwargs.get("dest") or TO_PC
        options: dict[str, Any] = {name: bool(kwargs.get(name, default)) for name, default in
                                   (("extras", False), ("maps", False), ("resume", True))}
        options.update(log=kwargs.get("log") or (lambda _m: None), status=kwargs.get("status"),
                       cancel=kwargs.get("cancel"))
        start = time.time()
        try:
            ssh = NacSsh(validate_ip(kwargs["nac_ip"]), int(kwargs.get("ssh_port", DEFAULT_PORT)))
            if dest == TO_PC:
                folder = kwargs.get("pc_folder")
                result = dump_to_pc(ssh, Path(folder).expanduser() if folder else None, **options)
            else:
                result = dump_to_usb(ssh, dest, **options)
            journal.after_state = {"folder": str(result.folder), "files": result.files,
                                   "minutes": round(result.seconds / 60, 1)}
            journal.status = ActionStatus.VERIFIED
        except BackupCancelled:
            journal.status = ActionStatus.FAILED
            journal.error = "Stopped. The finished files are kept: run it again to continue."
        except (SshError, OSError, ValueError) as e:
            journal.status = ActionStatus.FAILED
            hint = " Is SSH enabled? (Tasks > Set up SSH access)" if str(e).startswith("ssh ") else ""
            journal.error = f"{str(e).rstrip('.')}.{hint}"
        journal.duration = time.time() - start
        return journal
