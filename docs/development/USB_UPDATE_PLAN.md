# Installing, updating and removing NAC apps from a USB stick

A non-technical user installs, updates and removes the programs on a rooted NAC (nac-appserver and the
rest) without SSH, the UART or a PC tool — from a stick, or from the NAC page on a phone, which can also fetch
the newest release from GitHub itself (see "Where updates come from"). The user's side is
[USB_UPDATES.md](../guides/USB_UPDATES.md); this note is how the updater works.

## Where updates come from

Every update is one of the same files — `nac-release-<v>.tar.gz`, `nac-update-<app>-<v>.tar.gz`,
`nac-remove-<app>.txt`, `nac-speedmap-<region>-<date>.dat` — and the updater installs it the same way
wherever it came from. Three ways deliver a file:

- **A FAT32 stick** plugged into the car: no network, works with or without a bridge, any package size.
- **The NAC page on a phone or PC**, over the bridge's Wi-Fi or the Android Auto hotspot
  ([NAC_PAGE_ON_PHONE.md](../guides/NAC_PAGE_ON_PHONE.md)). The page sends the file to nac-appserver's
  `POST /update/<name>`, which drops it in the updater's inbox, `CUSTOM/.update-inbox/job-phone-<n>/`;
  `GET /update/<job>` reports progress (`nac/apps/appserver/src/upload.h`). The page gets the file two
  ways: **upload one** the person already has on the phone/PC, or **install from GitHub** (below).
- **The NAC UART Manager**, over SSH or its other transports, which puts packages in the same inbox
  (`nac_manager/usbupdate.py`).

The updater itself watches only two places — a stick and the inbox; the phone, the PC and GitHub all
arrive through the inbox. Nothing goes through the bridge's own flash: the programs are statically linked
and large (all of them about 1.8 MB), and the bridge's littlefs needs its free room for the web app to
grow. The NAC opens no raw port for root programs either — uploads go through nac-appserver and pass the
same checks as a stick's files.

### Install from GitHub, on the phone page

GitHub doesn't let another site's page read a file attached to a release, but it does let one read a file
from a branch (`raw.githubusercontent.com`). So `.github/workflows/downloads.yml` keeps the newest
released `nac-release-<v>.tar.gz` and a `latest.json` (`{version, file, size, sha256}`) in a
one-commit branch **`downloads`**, replaced on each release (pre-releases left out). The page
(`nac/webapp/src/release.js`, `PhoneUpdate.jsx`):

1. reads `latest.json` from `downloads/` for the newest version, file name and SHA-256;
2. if the NAC doesn't already have that release, downloads the tarball;
3. checks its SHA-256 **in JavaScript** (`release.js`) — the browser's `crypto.subtle` isn't there on a
   page served over plain `http`;
4. uploads it to the inbox as above.

Downloading needs the phone's internet and uploading needs the NAC's Wi-Fi, which a phone usually can't
have at once, so the downloaded file is kept until the NAC has it and the person can switch networks in
between. The fetch and upload use the host page's `NAC_DOWNLOAD` / `NAC_HTTP` hooks
(`nac-page.html`); a host with no `NAC_DOWNLOAD` just doesn't offer "Install from GitHub".

An older release than what is installed is refused from a stick unless `nac-allow-older.txt` is present,
but not from the inbox — the manager shows both versions and the page asks first.

## What the NAC gives us (firmware 42.01.72.32)

- udev mounts sticks at `/media/<volume UUID>` (labels ignored), `ro,nodev,nosuid,noexec`. The package is
  unpacked onto `/Data` first, so `noexec` on the stick doesn't matter.
- **Only FAT16/FAT32 is mounted** (`ID_FS_TYPE!="vfat"` is skipped), so sticks formatted exFAT never
  appear. The user instructions must say FAT32.
- Unplugging runs `umount -l`, so a stick pulled out mid-read makes the read fail, which stops an install
  before anything is replaced.
- BusyBox has `tar`, `gzip`/`gunzip`/`zcat` and `sha256sum`. Whether its `tar` takes `-z` isn't assumed:
  the updater uses `gzip -dc | tar -x`.

### BusyBox 1.21.1 on the NAC (vs 1.37 on the build VM)

Missing: the `command` builtin (the self-test uses `which`), `grep -x`, `stat`. Present: `local`,
`sleep 0.5`, `readlink`, `tar -z`, `mktemp`.

## Apps and packages

An **app** is a name (`appserver`, `topswipe`, ...) and the files it puts under `/Data/mnt-wt/custom/`.
**One package is one app:** a gzipped tar laid out like that folder, plus a few files at its top:

```
APP           one line: the app's name, e.g. appserver
VERSION       one line: a whole number that goes up, e.g. 13
bin/...       programs
start.d/...   its start-up script(s)
etc/...       default settings, written only if the file isn't there yet
share/...     data files that update with the app (mode 644), e.g. share/<app>/settings
install.sh    optional: run once after the files are in place
remove.sh     optional: undoes install.sh, kept for removal
```

- **No manifest, no signature.** gzip's CRC-32 catches a damaged copy (`gzip -t` fails, nothing installs).
- `VERSION` is compared for "different", not "newer", so an older package installs too (that's how a bad
  update is undone; a whole *release* needs `nac-allow-older.txt`, see below).
- `etc/` files are never overwritten: the user's settings survive updates, and a program works with an
  older settings file (missing keys get defaults).
- Only those top entries are allowed, checked with `tar -t` before unpacking (no `..`). An app name is
  lower-case letters, digits and `-`, never `all`. `share/` arrived with updater version 4; older updaters
  refuse a package that has it.
- `install.sh` runs as root with `CUSTOM` set, and must be safe to run twice (a power cut, a retry).
- Built by `tools/make_usb_update.py APP VERSION` from the programs `build_nac.py` commits and the scripts
  in `payload/`, with a table (`nac_manager/usbupdate.py`, imported so packages and the manager's records
  agree) of which files belong to which app: owner root, 755 for programs and scripts, 644 for the rest, LF
  line endings checked, same input → same bytes. It refuses a program that doesn't match
  `nac/manifest.json`, a CRLF or shebang-less script, a non-whole version, an unknown app, and a remove
  file for `usbupdate`. `--remove APP` (or `all`) writes the one-line `nac-remove-APP.txt`, and
  `--release N` builds the combined `nac-release-N.tar.gz` of every app stamped with version `N`.

### What the NAC remembers

One folder per installed app:

```
apps/<app>/VERSION     the installed version
apps/<app>/FILES       every file it installed, one path per line
apps/<app>/remove.sh   the package's remove.sh, if it had one
```

`FILES` is what removal works from, so a remove file carries no list and works without the package. The
manager's own installs write the same folder (with version `manager`, so any numbered package counts as
different and installs), so an app installed either way can be updated or removed either way.

## The updater: `start.d/40-usbupdate.sh`

A shell script started at boot by `start.sh`, looping every 5 s. Kept separate from nac-appserver on
purpose: a broken nac-appserver can still be replaced from a stick. Paths come from variables
(`MEDIA=/media`, `CUSTOM=/Data/mnt-wt/custom`) so it can run on the build VM with folders standing in.

Each round: find `nac-update-*.tar.gz` and `nac-remove-*.txt` under `/media/*`; skip a stick already
handled; else handle each file in name order (removals first, then installs, the `usbupdate` package last),
one file's error not stopping the others; write the result.

- **Which stick is handled** is remembered in `/tmp/nac-usbupdate.handled` as
  `/media/<UUID>|<mount ID> <USB device number>` per line. The vfat root inode is always 1 and the mount ID
  is reused, but the kernel counts the USB device number up on every plug-in (wrapping at 127), so a replug
  is told apart by that. A line with no `|` (from an older updater handing over) counts as the current mount.
- **A process belongs to an app** if `/proc/<pid>/exe` is one of its `bin/` files (or that path with
  ` (deleted)`, for a just-replaced program). Stop = `kill`, wait up to 5 s, then `kill -9`. Start = run
  the app's `start.d` scripts detached, as `start.sh` does. So the updater needs no pidfile names.

### Installing or updating

1. `gzip -t`; a failure is "the file is damaged".
2. Unpack into `custom/.update/` (same filesystem, so the moves are renames). A missing or odd `APP`/
   `VERSION` → "not a NAC update file".
3. Same version as `apps/<app>/VERSION` → "already installed". Two packages for one app on a stick →
   neither installed. A file another app lists in its `FILES` → not installed.
4. Stop the app's programs. Move each file into place with `mv` (a running program keeps its old inode, so
   no "Text file busy"); keep a replaced file as `<name>.old`; `etc/` only where none exists. Delete files
   the old `FILES` had and the new one doesn't (an update can drop a program).
5. Run `install.sh` if present; a failure leaves the version unrecorded (so a replug retries) and goes on.
6. Write `FILES`, copy `remove.sh`, write `VERSION` **last** (a power cut before this installs again next
   time). Start the app's services. Remove `.update/`.

### The updater updating itself

The `usbupdate` package is handled last, and the old updater writes the result (its own line included)
before handing over. The new version runs at once, not at the next boot (a NAC may seldom boot):

1. `sh -n` on the new script (syntax only, runs nothing); a failure installs nothing.
2. Install it like any app: `mv` replaces the old script. Safe while the old one runs — `sh` reads from the
   inode it opened, which a rename leaves untouched. Never overwrite the running script in place
   (`cp`, `cat >`): `sh` would carry on in the middle of the new text.
3. `--selftest` on the new script (its tools, `CUSTOM` writable, the records readable). A failure moves
   `.old` back, records the old version, reports "kept <old>" and carries on with the old one — the
   rollback for the one app whose mistake would lock out USB updates.
4. `exec sh` on the new script; the handled list is kept, so it doesn't re-handle the stick.

A new updater must read the records an older one wrote; if the format ever changes, add `apps/FORMAT`
(a number, missing = 1) and convert on start.

### Removing

For `nac-remove-<app>.txt` (content ignored, only the name counts): no `apps/<app>/` → "isn't installed";
`usbupdate` → refused (that would end USB updates); else stop the programs, run `remove.sh` (a failure is
reported, removal goes on), delete every `FILES` entry except `etc/` files and their `.old` copies, delete
`apps/<app>/`. `nac-remove-all.txt` does this for every app but `usbupdate`, the way back to a NAC with
only SSH, the boot hook, the updater and the settings files.

### The result, and the on-screen page

After the files are handled: remount the stick read-write, write `nac-update-result.txt` (the time, then
one line per file: app, old→new version or "removed", or the error), `sync`, remount read-only. The same
lines go to `custom/update.log`.

From the first change (or when there's a problem to report) the updater opens the browser with its own
page, `/tmp/nac-usbupdate-ui/update.html` — part of the script, so the updater stays one file:

- The page re-reads `status.js` beside it every second as a `<script>`, with a new query each time
  (`status.js?<time>`; a fixed name served the cached copy). It needs no server (nac-appserver is replaced
  by the same update). File names from the stick are reduced to ASCII, quoted, and shown with `textContent`.
- Showing it runs detached (`ui_show`, up to 2 minutes), so a browser that doesn't answer never holds up an
  update. For the first 3 minutes of uptime the boot loads its own start page over ours, so the page is put
  back, at most 3 times.
- Also shown for the inbox (a file from the manager or a phone; `stick:0` in `status.js`), not for the
  one-time setup (`--apply-setup`), and not for a version already installed or a refused older release (a
  stick left in the car must not open it at every start).

A release older than an installed app is refused unless `nac-allow-older.txt` is on the stick or it comes
from the manager. Versions from 9000 on are test builds, which any normal release replaces
([RELEASES.md](RELEASES.md)). Of several releases the newest is used; if that one is damaged, nothing is
installed.

## Getting the updater onto a NAC the first time

It needs the boot hook and `start.sh`, which come with permanent SSH (Tasks → Enable SSH access, Keep after
reboot). Then Tasks → **USB updates: install** copies `40-usbupdate.sh` and writes `apps/usbupdate/`.
Rooting a NAC still needs the UART once; this covers everything after that.

## What it can't do

- **Change the read-only root filesystem** (a systemd unit, an `ld.so` drop-in): remounting `/` unattended
  from a stick is too risky, so those stay with SSH and the manager. `install.sh` must not remount `/`.
- **Root a NAC:** the boot hook and updater must already be there.
- **Replace web-app pages:** `www/` belongs to nac-appserver (the bridge app's copy). Extra NAC pages
  (`WEBAPP_ROADMAP.md`) would be an app with a folder of its own.

## Trade-offs taken

- **No signature:** anyone who can plug a stick into the car can install programs, or run an `install.sh`,
  as root — the same as physical access to the cabin. If it ever matters, a confirmation tap on the screen
  is the cheaper fix, a signature the stronger one.
- **No automatic rollback:** the previous files stay as `.old`, and an older package puts the old version
  back; `nac-remove-all.txt` is the last resort.
- **Feedback only on the stick:** the user reads the result file on a PC (the on-screen page softens this).

## Tested by

`tools/test_usbupdate.py` runs the updater's cases on the build VM and, with `--nac`, on the NAC itself
(fake services are busybox copies named `sleep`, so `/proc/<pid>/exe` is the app's file). Packages are
checked by `tests/test_make_usb_update.py`, including one test that fails when a new `start.d` script or
program isn't given an app or listed as left out on purpose.

## Open points

- Whether the NAC stays awake long enough after the engine stops to finish (an install takes seconds, but
  the instructions say "car on").
- What the HMI shows when a stick with update files, or an empty stick, goes in.
- Whether removing an app should also delete its settings (kept now; a `nac-remove-<app>-settings.txt`
  could, if users ask).
