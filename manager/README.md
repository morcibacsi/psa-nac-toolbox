# NAC UART Manager

Part of [psa-nac-toolbox](../README.md), where the apps and the first setup are introduced.

A Windows-hosted Python terminal application to manage a Peugeot/Citroën NAC head unit, and to install and configure the toolbox's apps on it. It starts from the NAC's debug UART serial console and works over SSH once that is set up.

## Features

- **TUI Dashboard** — Serial connection status, device info, secure time (the clock update certificates are checked against), kernel/BusyBox version, IP, free space, firewall summary
- **Interactive Console** — A shell with live output, answers to a command's questions, Ctrl+C and command history ([details](#console-tab))
- **Commands over SSH** — once Dropbear runs, commands go through one persistent SSH shell
  (fast); the UART is the fallback whenever SSH isn't available
- **Shell over a WebSocket relay** — works without the serial cable, through a relay such as `ws://192.168.4.1/ws/shell`
- **Shell straight over TCP** — also without the cable, to a shell the NAC serves itself, such as `nc -llp31337 -e/bin/sh`
- **PC-free setup handoff** — prepare one FAT32 pen drive with an ESP32-delivered loader, a permanent USB updater, selected apps and predefined settings ([contract](../docs/development/PC_FREE_SETUP.md))
- **Action Framework** — Extensible registry of device management actions with preview, execute, verify, and undo
- **File Transfer** — Windows-to-NAC binary transfer via UART-managed netcat receiver with SHA-256 verification
- **Dropbear SSH Deployment** — One-click transfer and setup of dropbearmulti with automatic symlink creation
- **Firewall Management** — Add/remove scoped iptables rules with exact undo; snapshot/restore
- **Service Lifecycle** — Start/stop managed processes (netcat shell, Dropbear SSH, FTP) with PID tracking
- **Journal** — SQLite-backed operation log with timestamps, commands, undo metadata, and export
- **CLI Mode** — `--no-tui` for scripted use: `nac-manager action list`, `nac-manager action run`, etc.
- **Monitor** (F9) — live CPU per core, memory, swap, CPU temperature, network rates, Wi-Fi link (network, signal in dBm and SNR, bit rate, channel), filesystems and a sortable, filterable process list (CPU %, memory, threads, state); samples every 2 s over SSH, every 5 s or more over the UART
- **ELM327** (F12, over SSH) — scan for and pair adapters, send read-only diagnostic commands, and read zones from a PyPSADiag KWP HAB profile. [Setup and commands](../docs/research/BLUETOOTH_SPP.md#nac-adapter-management-and-bench-client)
- **Live view & remote touch** (over SSH) — the NAC's screen in your browser, updated as it changes; clicks and drags on it are touches on the NAC, a right-click is a three-finger tap (the home menu), and a button saves the picture as PNG (Tasks → Screen & diagnostics → View and control the screen, or `nac-liveview`)
- **Swipe volume** — drag along the top bar of the NAC's screen to change the volume; a small C program on the NAC (`nac/apps/topswipe/src`), configurable through `/Data/mnt-wt/custom/etc/topswipe.conf` (Tasks → Apps & updates → Swipe volume)
- **App service** — serves the bridge's web app from the NAC itself on `ws://127.0.0.1:18300`, so Connected Apps starts without waiting for the bridge's Wi-Fi; a small C program on the NAC (`nac/apps/appserver/src`), used by the bridge app's loader v4 (Tasks → Apps & updates → App service; see `WEBAPP_ROADMAP.md`)
- **Android Auto turn-by-turn** — the phone's next turn and the distance to it while Android Auto navigates, for the web app (nac-appserver's `navigation.json`); a small hook loaded into the NAC's Android Auto service (`nac/apps/aanav/src`), switched on and off through `/Data/mnt-wt/custom/etc/aanav.conf` (Tasks → Android Auto → Android Auto turns; see [docs/research/ANDROID_AUTO.md](../docs/research/ANDROID_AUTO.md))
- **Wireless Android Auto** — Android Auto without the cable, over the NAC's own hotspot (`nac/apps/aawifi/src`; Tasks → Android Auto → Wireless Android Auto; see [docs/research/AA_WIRELESS.md](../docs/research/AA_WIRELESS.md))
- **External patches** — install, update and remove the features of [NAC UNCHAINED](https://github.com/Omelnyk55/nac_unchained), made by other people: see [below](#external-patches-nac-unchained)
- **Texts** — your own words in the NAC's interface, for example for the scents of the air freshener: search for a text, type the new one (Tasks → Apps & updates → Texts → Edit texts, over SSH; see [docs/guides/TEXTS.md](../docs/guides/TEXTS.md))
- **Android Auto full screen** — Android Auto across the whole screen instead of a window; firmware 42.01.72.32, 42.03.31.32 and 42.03.33.42 (`nac/apps/aafs/src`; Tasks → Android Auto → Android Auto full screen; see [docs/research/AA_FULLSCREEN.md](../docs/research/AA_FULLSCREEN.md))
- **Outside temperature in Android Auto** — the outside temperature in a small box over Android Auto, on 800x480 screens and on 1920x720 with full screen (`nac/apps/aatemp`; Tasks → Android Auto → Outside temperature in Android Auto; see [docs/research/AA_FULLSCREEN.md](../docs/research/AA_FULLSCREEN.md#the-outside-temperature-over-android-auto-2026-12-31))
- **App updates** — apply a release bundle from the manager or from a FAT32 USB stick (Tasks → Apps & updates → Update NAC apps). See [USB_UPDATES.md](../docs/guides/USB_UPDATES.md).
- **Programs for the NAC** — C sources in `nac/`, cross-compiled on a Linux build machine by `tools/build_nac.py` (see [nac/BUILD.md](../nac/BUILD.md))
- **Screenshot** (over SSH) — save what a NAC display shows as PNG (Tasks → Take a screenshot, or `nac-screenshot`)
- **Firmware backup** (over SSH) — raw NAND, UBI volumes and eMMC partitions, each SHA-256 verified end to end, resumable (Tasks → Back up firmware, or `nac-backup`)
- **Dump for the NAC emulator** (over SSH) — the NAC's system in the format of the [PSA NAC Emulator](https://github.com/DrumSlayers/psa-nac-emulator), to this PC or to a USB drive on the NAC: see [below](#dump-for-the-nac-emulator)

In **Tasks**, every task is listed, grouped by purpose (scroll for Files & transfers, Browser,
Network & services and System); **Search tasks** narrows the list.
Every action the manager has is reachable from a task here (`tests/test_tasks.py` checks it).
Choose an app under **Apps & updates** or **Android Auto** to see its installed version and controls.
**Technical details** shows the commands for the selected task.

## Commands over SSH, UART as fallback

After connecting to the UART and discovering the NAC, the manager tries SSH to the NAC's address
(`[network] nac_ip`, or the discovered one) on `ssh_port`. If Dropbear answers, every command the
actions and tabs run goes through one long-lived `ssh ... sh` session instead of the 115200-baud
console (a command takes a few ms instead of tenths of a second, and long listings come back
quickly). The Dashboard shows which way commands go ("Commands via SSH ..." / "Commands via UART").

- SSH not running or not reachable: commands use the UART, and SSH is tried again every 30 s
  and right after "Start Dropbear SSH" or a firewall rule change.
- The SSH session drops: the next command reconnects, or uses the UART if that fails. A command
  that was running when the session died is not repeated on the UART (it may already have run).
- Firewall rule changes and starting Dropbear always run on the UART console, so they can't cut
  off their own connection.
- The Console tab uses SSH too, in a session of its own (see [Console tab](#console-tab)).
- Untick **UART / relay: send commands over SSH when it answers** on the Dashboard to keep every command
  on the UART or the relay. It works while connected too, and is remembered; until it is first changed,
  `use_ssh` under `[network]` decides (the command line always goes by that). Tools that need SSH (the live
  view, screenshots, backups) still use it.
- **Connect SSH** on the Dashboard connects without the UART at all (Dropbear must already be
  running, e.g. permanent SSH). Everything then goes over SSH, with no fallback. The address
  and port are remembered, like the COM port (`~/.nac-manager/settings.json`).

## Console tab

A command runs until it ends, however long that takes. Its output shows as it arrives, and while it
runs, what you type goes to it as an answer, so installers that ask questions work. Just Enter is an
answer too. **Ctrl+C** stops the command (with text selected it copies, as elsewhere), and **Ctrl+D**
in an empty field ends its input, e.g. for `cat`. The current directory is kept between commands.

It works by lines: full-screen programs such as `vi` or `top` need a real terminal (PuTTY, `ssh`).

- **Over SSH** the Console has a session of its own, so the other tabs keep working meanwhile.
- **Over the UART, a relay or a TCP shell** there is only one shell: commands from the other tabs wait
  until the Console's command has ended.
- **A relay or a TCP shell** has no terminal. Ctrl+C there ends the processes the command started;
  if that doesn't help, a second Ctrl+C stops waiting for it.

## Shell through a WebSocket relay

**Connect relay** on the Dashboard uses a shell on the NAC through a WebSocket relay (an ESP32) instead
of the COM port, for example `ws://192.168.4.1/ws/shell` (`192.168.4.1` alone means the same). The NAC
runs `/bin/sh` with a TCP connection to the relay; this PC must be on the relay's network. The address
is remembered; the first one comes from `url` under `[relay]`.
On the command line: `nac-manager action run <id> --relay ws://192.168.4.1/ws/shell`.

It takes the serial port's place everywhere: where this README says UART, the relay does the same, and
commands go over SSH when Dropbear answers. The differences:

- The relay also accepts a connection when the NAC isn't connected to it. The manager then reports that
  no shell answers, instead of "Connected".
- The shell has no terminal, so a command that hangs can't be stopped, except in the Console tab
  ([how](#console-tab)): the next ones wait until it ends. Reconnecting doesn't help, because the relay
  keeps the same shell.
- Commands from the other tabs get an empty input.
- SSH needs a route from this PC to the NAC's own address. If there is none, untick the SSH
  checkbox on the Dashboard, or the manager tries SSH again every 30 s, and a command waits for that attempt.
- Only `ws://` works, not `wss://`. The connection is neither encrypted nor has a login of its own.
- When the relay goes away, the Dashboard shows Disconnected (after up to about 25 s if the Wi-Fi
  just dropped). Connect again by hand.

If it doesn't work, run the test while on the relay's network (about half a minute, changes nothing on
the NAC):

```bash
python -m nac_manager relay-test                  # or: relay-test ws://<address>/ws/shell
```

It checks that the relay is alive, that a shell answers, that long output and long commands arrive
complete, and that connecting a second time works.

Every relay connection, from the test or the Dashboard, also writes a file to `relay_logs/`
(`log_dir` under `[relay]`; the Activity Log shows its name) with the handshake and every message in
both directions, with timestamps. It holds everything typed and shown in the shell.

## Shell straight over TCP

**Connect shell** on the Dashboard connects straight to a bare shell the NAC serves on a TCP port, with no
relay in between: for example the one `nc -llp31337 -e/bin/sh` starts, at `192.168.4.2:31337` (the port
may be left out: 31337). The address is remembered; the first one comes from `address` under `[tcp_shell]`.
On the command line: `nac-manager action run <id> --shell 192.168.4.2:31337`.

It works like the relay (see above: no terminal, no Ctrl+C, commands over SSH when Dropbear answers),
with these differences:

- Each connection gets its own shell. One left busy by a command that hangs is not met again: reconnect.
- If nothing listens on the port, or the NAC's firewall drops this PC, connecting fails at once (or after
  5 s) instead of seeming to work.
- Command lines may be longer (4000 bytes instead of 1400).
- The traffic log goes to `relay_logs/` too, named `tcp-*.log`.

## PC-free setup from a pen drive

The interactive way is **Tasks → Apps & updates → Prepare PC-free setup USB**.
It runs on the PC without a NAC connection. Browse to the mounted FAT32 drive,
then expand an app's collapsible section to choose whether to include it and
optionally tick **Apply the chosen … settings after install** to edit the
settings it contributes. Each heading summarizes its state, for example
“Swipe volume — included, settings selected” or “not included”; a validation
problem opens its section automatically. Unticked apps are left out; an app
whose settings box is unticked uses package defaults and keeps existing NAC
settings. The preview shows the selected apps, dependencies and settings, and
**Prepare setup USB** writes the envelope.

The same builder is available from the command line, also without connecting to
a NAC:

```powershell
cd manager
python -m nac_manager.setup_usb prepare --dest E:\ --profile setup-profile.example.toml
# equivalently:
nac-setup-usb prepare --dest E:\ --profile setup-profile.example.toml
```

`--dest` is the root of a mounted FAT32 drive. The command writes
`E:\nac-setup\` with `FORMAT`, `SHA256` and `setup.tar.gz`; an existing envelope
is only replaced with `--force`. Without `--profile` the apps use their normal
defaults. `--apps topswipe,aawifi` selects apps (dependencies are added);
without it every app is included. `--version` sets the package version, and
defaults to the manager's own release number (0 when run from a checkout). The updater is always bundled separately.

The profile is a TOML file with `[settings.<app>]` tables. See
[`setup-profile.example.toml`](setup-profile.example.toml) for all supported
settings. Values are checked with the manager's existing app settings code.
Only the keys you list are patched on the NAC: other lines and comments in an
existing config stay, missing keys are appended, and a changed config is kept
as `<file>.nac-profile.bak`. Apps installed for the first time start with the
package defaults and then get the selected values.

To install without a PC in the car:

1. Flash the `nac-shell-bridge` firmware to the ESP32-S3. Plug it into the NAC;
   it opens the shell, writes the embedded loader to
   `/Data/mnt-wt/custom/.nac-handoff/`, verifies it and waits for the loader's
   confirmation. **Solid cyan** on the ESP32 LED means safe to unplug. If the
   NAC restarts before the next step, plug the ESP32 in again.
2. Remove the ESP32 and insert the prepared drive. The loader checks the
   SHA-256 and gzip integrity on `/Data`, runs the bundle, and retires itself
   only after the permanent USB updater is installed, running and set to
   start at boot. The result is written to `nac-update-result.txt` on the
   drive and `CUSTOM/update.log`; detailed first-run logs are in
   `/tmp/nac-custom/`.
3. The setup runs only this once. From then on the USB updater installs the
   normal release and update packages, and ignores `nac-setup/`; the ESP32 is
   not needed again.

The outer format is deliberately small and stable; app choices, settings,
packages and the updater can change on the drive without flashing the ESP32
again. The full v1 contract, paths, recovery rules and trust boundary are in
[`docs/development/PC_FREE_SETUP.md`](../docs/development/PC_FREE_SETUP.md).

## External patches (NAC UNCHAINED)

**Tasks → External patches → NAC UNCHAINED → Open** installs the features of
[NAC UNCHAINED](https://github.com/Omelnyk55/nac_unchained). It isn't part of this
project: the manager downloads the author's release from GitHub and runs the
author's installers on the NAC. Problems with a feature belong on that project's
page. Its licence allows noncommercial use only.

**Mixing features from different sources can have unwanted side effects.** The page
refuses the clashes we know of (below), but not every combination has been checked.

1. Connect over SSH, open the page and press **Download newest**. Releases stay in
   `~/.nac-manager/external/`, so installing works without internet. Without
   internet on this PC, enter the path of a source zip downloaded from GitHub's
   releases page elsewhere and press **Open zip**.
2. Choose features with Space and press **Install**, then **Reboot**. The job runs
   on the NAC by itself, so a Wi-Fi drop doesn't stop it.
3. **Update all** installs every installed feature again from the opened release.
   Releases are never mixed: installing one feature also updates the others.
   An older release isn't installed over a newer one: remove the features first,
   with the release they came from.
4. **Remove** runs the author's uninstaller. After the reboot, **Check removed**
   shows whether anything is left.

The page refuses a feature that isn't made for the NAC's firmware, and one that
clashes with our Android Auto turns, Wireless Android Auto or Full screen while
that is switched on. The manager and the NAC's settings page also refuse to switch
those on while a clashing feature is installed. If both get there some other way, for
example with the author's installer run by hand, ours stays off from the next boot and
the settings page says why. The checks on the NAC need this release's Android Auto apps
and App service (Tasks → Apps & updates → Update NAC apps).

**Not tried yet:** a real installation through the manager on a supported NAC. See the
[plan](../docs/development/EXTERNAL_PATCHES_PLAN.md).

## Permanent SSH (starts at every boot)

Tasks → Connect → Set up SSH access with **Keep after reboot** puts Dropbear in `/Data/mnt-wt/ssh` (the
NAC's writable flash) instead of `/tmp/ssh`, and starts it at every boot:

- `/tmp/ssh` is linked to `/Data/mnt-wt/ssh`, so the bundled dropbearmulti (built with
  `/tmp/ssh` paths), the session wrapper for GUI SCP clients and `/tmp/scp` work unchanged.
  The host key stays the same across reboots.
- `/Data/mnt-wt/custom/start.d/50-ssh.sh` opens the SSH port to **any address** (optionally
  only on one interface), then starts Dropbear: root with a blank password.
- The one change on the read-only root filesystem is the boot hook
  `/etc/systemd/system/nac-custom.service` (+ its link in `lazy.target.wants`). It runs
  `/Data/mnt-wt/custom/start.sh` after the NAC's own firewall is loaded, which starts every
  `start.d/*.sh` in the background (logs in `/tmp/nac-custom/`). Custom services can add their
  own scripts there. `touch /Data/mnt-wt/custom/disabled` skips them all at the next boot.
- The Dashboard shows whether permanent SSH is installed (port, address, boot hook), and
  Set up SSH access is unavailable while it is: remove it first to change it.
- Tasks → System → Remove permanent SSH stops Dropbear, closes the port and deletes the files; the boot
  hook stays unless that option is ticked.

The scripts are in the repo at the paths they get on the NAC, under
[`nac/system/startup/`](../nac/system/startup) and [`nac/system/ssh/`](../nac/system/ssh) (`Data/mnt-wt/custom/start.sh`,
`Data/mnt-wt/custom/start.d/50-ssh.sh`, `etc/systemd/system/nac-custom.service`,
`tmp/ssh/session.sh`; LF line endings, enforced by `.gitattributes`). The install copies them
unchanged: over SSH when the manager has a working SSH connection, else through the shell in
chunks. It checks each file's SHA-256 on the NAC before moving it into place, and keeps a
different file it replaces as `<name>.bak`. The port and interface go into
`/Data/mnt-wt/ssh/ssh.conf`, which `50-ssh.sh` reads. You can also copy the files by hand
(e.g. with scp) or edit them on the NAC.

Commands sent over the serial console are limited to 1000 bytes (BusyBox's line editor cuts off
longer lines and leaves the shell waiting); the runner refuses longer ones.

## SSH tools

Both need Dropbear running on the NAC (Tasks → Connect → Set up SSH access); they don't need the UART connection.

```bash
python -m nac_manager.screenshot                  # main display -> screenshots/
python -m nac_manager.screenshot --fb 2 --every 5 # second display, every 5 s
python -m nac_manager.liveview                    # live view + remote touch -> http://127.0.0.1:8765/
python -m nac_manager.backup --list               # what can be backed up, sizes
python -m nac_manager.backup                      # NAND + UBI volumes + eMMC boot areas/p1 -> backups/nac-<time>/
python -m nac_manager.backup --group emmc-p2 --out backups/nac-<time>   # add to / resume a backup
```

The live view runs a small native program on the NAC over SSH (`nac-liveview`, from
`nac/tools/liveview/`; copied to `/Data/mnt-wt/custom/bin` when it's missing or a different build).
It sends only the 128x48 tiles that changed, compressed by its own deflate encoder on all 4 cores,
as an XOR with the old tile when most of the tile stayed the same. While nothing changes it reads
every 4th row 20 times a second (~10 ms a check, ~30% of one core) and answers once a second.
Colours are cut to 5 bits per channel by default, because the NAC's Wi-Fi is the slow part: a full
1920x720 repaint is ~85 kB (~0.5 s) instead of ~300 kB in full colour ("full colour" on the page,
or `--full-colour`). On the bench, a tap's result is on the page in ~0.2 s and complete in ~0.8 s
(the HMI's own animation included). Touches use a second
SSH session, so they never wait behind a picture update (~0.1 s). Touches are written to `/dev/input/event0`, the touchscreen
device the Wayland compositor reads, as multi-touch events. The touch driver (`lvds_ts.ko`) uses
0..799 on both axes, stretched over the screen. Each touch is held for at least 80 ms, because the
NAC ignores shorter ones. A right-click on the page is a three-finger tap, which opens the home
menu: multi-finger touches go to `/dev/input/event1` ("Global Gestures", read only by the HMI's
`HMIInternalApplication`), not to the touchscreen device. **Save screenshot** on the page saves
the picture as shown (PNG, 1920x720; in 5-bit colour unless full colour is on). The NAC has no Linux keyboard device: its buttons come from the vehicle
microcontroller (`/dev/vuc_key`), so keys can't be sent yet.

A backup folder holds one image per device, `manifest.json` (sizes, SHA-256, NAC warnings such as
ECC errors), `SHA256SUMS` (check with `sha256sum -c SHA256SUMS`) and `info.txt` (partition tables,
mounts, versions). Small NAND partitions are also dumped raw without ECC, with OOB data: the i.MX
boot structures in `mtd0` use their own ECC layout and read back as "uncorrectable" through the
normal path. UBI volumes and eMMC partitions that are mounted read-write are copied while in use.
The link manages about 2-3 MB/s: the default set (~2 GB) takes ~15 minutes; the maps partition
(p4, ~26 GB) takes hours.

With a USB drive plugged into the NAC, the images can be written straight onto it instead
(`--usb`, or "Save to the USB drive on the NAC" in the task) — the data then never crosses the
network. The NAC mounts USB drives read-only; the drive is remounted read-write for the backup
and read-only again afterwards. Each image is hashed while it is read, then read back from the
drive (after dropping the page cache) and hashed again; only matching copies are kept. Images
over 2 GiB are split into 1 GiB parts (`name.img.000`, `.001`, ...; join them with
`cat` or `copy /b`), because the NAC may not write larger files. Parts made before 2027 are wrong beyond 4 GiB although their checksums
match: run the backup again with the same folder to copy them again. The backup goes into `nac-backup-<time>/` on the drive.

```bash
python -m nac_manager.backup --list               # also shows the USB drive(s) on the NAC
python -m nac_manager.backup --usb                # default groups onto the USB drive
python -m nac_manager.backup --usb --all --out nac-backup-<time>   # everything / resume
```

## Dump for the NAC emulator

Tasks → Screen & diagnostics → **Dump the NAC for the emulator** makes the folder that the
[PSA NAC Emulator](https://github.com/DrumSlayers/psa-nac-emulator) needs (`./nac-emu setup <folder>`).
**Save to** offers this PC and every USB drive the NAC has mounted; **Refresh** looks again after you
plug one in. Needs SSH.

- **This PC:** the dump goes into `backups/nac-dump-<time>/`, or into the folder you choose. How long it
  takes depends on the NAC's Wi-Fi: 40 minutes at 2.5 MB/s, but hours on a slow link. After a lost
  connection it goes on by itself with the first missing file.
- **USB drive:** goes into `nac-dump-<time>/` on the drive, several times faster. The NAC copies on its
  own, so a lost connection or a closed manager doesn't stop it: run the task again to follow it. At
  the end everything is read back from the drive and checked, and the drive is read-only again.

The dump is about 6 GB: `system.tar`, the partitions mtd0, mmcblk1p1, p2 and p3 in pieces of 256 MiB,
and `MD5SUMS`. Two options add what the emulator doesn't read: the other NAND and boot areas (~1.1 GB)
and the maps partition (~26 GB). **Stop** keeps the finished files; the next run continues an
unfinished dump of the same NAC, unless you untick that.

**Without a PC:** with the App service installed, the NAC Toolbox page on the car's screen makes the
same dump to a USB drive: **Logs → Dump the NAC → Start dump**. With more than one drive plugged in it
asks which one. The page and the manager see each other's dumps: either can show one that runs, or
continue one that was interrupted.

A dump holds personal data (contacts, Wi-Fi keys, phone pairings, the car's identity): don't share it.

```bash
python -m nac_manager.emulator_dump --list                # files to copy, USB drives on the NAC
python -m nac_manager.emulator_dump                       # to backups/ on this PC
python -m nac_manager.emulator_dump --usb /media/<drive>  # to that USB drive
```

## Quick Start

```bash
# Install in development mode
cd manager
pip install -e ".[dev]"

# Launch TUI
python -m nac_manager

# Or use CLI mode
nac-manager --no-tui ports
nac-manager --no-tui action list
nac-manager --no-tui status
```

## Configuration

Copy `config.example.toml` to `config.toml` and adjust:

```toml
[serial]
port = "COM3"
baud = 115200

[network]
transfer_port = 9001
ssh_port = 2222
```

## Typical Workflow

1. **Connect** — Select COM port and connect to the NAC UART console
2. **Discover** — Auto-detects hostname, kernel, IPs, BusyBox version, free space
3. **Transfer Dropbear** — Use the Transfers tab to send `dropbearmulti` to `/tmp/ssh`
4. **Start SSH** — Use the Services tab to start Dropbear on port 2222
5. **Connect via SSH** — `ssh -p 2222 -o StrictHostKeyChecking=no root@<NAC_IP>`

## File Transfer Pipeline

The transfer system automates what was previously a manual multi-step process:

1. Creates destination directory on NAC
2. Adds temporary scoped firewall rules (INPUT + OUTPUT)
3. Starts `busybox nc -l -p PORT > file.part` via UART
4. Streams file bytes over TCP from Windows Python
5. Verifies byte count and SHA-256 hash on both sides
6. Renames `.part` to final filename
7. Cleans up firewall rules in a finally block
8. Records every step in the journal

## Architecture

```
src/nac_manager/
├── __main__.py          # Entry point (TUI + CLI)
├── app.py               # Core controller (business logic)
├── config.py            # TOML configuration
├── models.py            # Data models
├── events.py            # Textual message bus events
├── transports/          # Serial UART, WebSocket relay, TCP shell, SSH shell, mock transport
├── shell/               # Command runner, SSH/UART hybrid runner, discovery, quoting
├── actions/             # Extensible action framework
│   ├── base.py          # Action base class
│   ├── registry.py      # Auto-discovery registry
│   ├── device_info.py   # Diagnostics
│   ├── firewall.py      # iptables management
│   ├── services.py      # Process lifecycle
│   ├── transfers.py     # File transfer orchestration
│   └── files.py         # Remote file operations
├── transfers/           # TCP send, checksums
├── journal/             # SQLite storage
└── tui/                 # Textual UI screens
```

### Adding a New Action

```python
from nac_manager.actions.base import Action, ActionParam, ActionPlan
from nac_manager.actions.registry import register
from nac_manager.models import DangerLevel, Reversibility

@register
class MyAction(Action):
    id = "my_action"
    name = "My Action"
    description = "Does something useful"
    category = "custom"
    danger = DangerLevel.LOW
    reversibility = Reversibility.FULLY
    params = [ActionParam("target", "Target path")]

    def check(self, **kwargs): return []
    def plan(self, **kwargs): return ActionPlan(nac_commands=["echo hello"])
    def apply(self, journal, **kwargs):
        r = self._runner.run("echo hello")
        journal.status = ActionStatus.VERIFIED
        return journal
    def undo(self, journal):
        journal.status = ActionStatus.UNDONE
        return journal
```

## Running Tests

```bash
pip install -e ".[dev]"
pytest tests/ -v
```

Tests use mocked transports — no real hardware needed. For hardware integration testing, set the `NAC_TEST_PORT` environment variable.

## Known Limitations

- **FTP via netcat wrapper**: PASV advertises `0.0.0.0`, breaking directory listings in most clients. Marked experimental.
- **NAC-to-Windows download**: Not yet implemented (marked as future plugin).
- **Base64 UART fallback**: Not yet implemented for UART-only file transfer.
- **Read-only rootfs**: All writes go to `/tmp` (tmpfs, cleared on reboot).
- **No TLS/auth**: This is a local developer tool for an isolated test device with existing root UART access.

## Target Device

Peugeot/Citroën NAC head unit:
- Linux 3.10.53, ARMv7 (Freescale i.MX6)
- BusyBox 1.21.1
- Read-only UBIFS root, writable `/tmp` (~400 MB)
- UART root console (no password)
- iptables with default DROP policies
