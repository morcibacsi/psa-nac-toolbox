# External patches: other people's add-ons in the manager

Status: first version built (2026-12-24), for
[NAC UNCHAINED](https://github.com/Omelnyk55/nac_unchained). Its installers have
**not** been run through the manager on a real NAC yet: see [Testing](#testing).

## Goal

Install, update and remove NAC UNCHAINED's features from the manager, in a
section of their own, apart from our apps. The manager downloads the author's
releases. A USB stick may come later.

## Decisions

- **We are a front end, not a fork.** The author's own `install.sh`,
  `uninstall.sh` and `check-clean.sh` do the work. They know the firmware
  checks, the backups and how to undo everything. We change none of their files.
- **Nothing of theirs is in our repository or releases.** It is licensed under
  PolyForm Noncommercial 1.0.0. Users get it from the author's page.
- **One source, one module.** `unchained.py` knows NAC UNCHAINED,
  `external.py` only downloads and keeps GitHub releases. A plugin system for a
  single source isn't worth it.

## How it works

1. **Download** (`external.py`). The newest release's tag is resolved to its
   commit, and the source zip of that commit is downloaded: the releases have no
   files or checksums of their own. The commit is also in the zip's comment and
   must match. Zips are kept in `~/.nac-manager/external/nac_unchained/`, so
   installing needs no internet. A zip downloaded by hand can be opened too.
2. **Read** (`unchained.py`). The list comes from each feature's `about.txt`
   (name, description, firmware, alternative, question), so new features appear
   without a manager update. Nothing is unpacked on the PC.
3. **Status.** `setup_assets/nac_unchained.sh` runs on the NAC and reports the
   installed features, our own apps that are on, free space, and the firmware,
   which the release's own `fw-detect.sh` recognises by its files.
4. **Install, remove, check.** Only `_framework` and the chosen features go to
   `/tmp/nac-external/nac-unchained` (over SSH), which every reboot empties. The
   script runs as a job of its own: a Wi-Fi drop doesn't interrupt it, and the
   manager reads its log until it ends.

What the manager needs from the author's scripts (checked when a release is
opened; a feature that lacks something can't be chosen):

| What | Used for |
|---|---|
| `NN_Name/about.txt` with `NAME`, `FIRMWARE`; `INFO`, `ALT`, `ASK*` | the list, the checks, the question |
| `install.sh --no-reboot`, `uninstall.sh --no-reboot` | no questions about a reboot |
| `oip-pi-androidauto.service` in `uninstall.sh` | which features clash with our Android Auto apps |
| `NACU_FW_OK` | the yes for the firmware, which they check again |
| `NACU_FEATURE_ANSWER` | the answer to a feature's question |
| `/opt/nac-unchained/features/NN-*`, `DISABLED` | what is installed |

## Rules

- **Firmware:** a feature installs only on a version its `about.txt` names, as
  recognised by `fw-detect.sh`. The author's installers also allow an unknown
  firmware after a question. The manager doesn't.
- **One release at a time:** the author tests a release only as a whole.
  Installing one feature therefore also reinstalls the others that came from
  another or an unknown release. The manager records each feature's release in
  `/Data/mnt-wt/custom/etc/external/nac-unchained`.
- **No older release over a newer one:** it doesn't know the newer one's parts and
  would leave them on the NAC (the author says so since v2.0). The manager refuses
  to install it, and warns before it removes a newer feature with it. Features
  installed by hand have no recorded release, so there it can't tell.
- **Alternatives** (`ALT`, now 04 and 06) are never installed together.
- **Our own apps:** features that load a library into the Android Auto service
  (now 02, 04 and 06) and our Android Auto turns, Wireless Android Auto and Full
  screen each write their own `LD_PRELOAD` for `oip-pi-androidauto.service`.
  systemd uses only one, so the other side silently stops working. Feature 03
  does the same job as our Full screen. The manager refuses the feature while
  such an app is on, and refuses to switch such an app on while the feature is
  installed. The NAC checks too, whoever makes the change:
  - `nac_unchained.sh` refuses the whole install before it changes anything.
  - Each of the three apps has a script `share/<app>/clash`, which prints what is
    in its way. Their start scripts run it at every boot and change, and leave
    the app off, with the reason in its state. This also covers features
    installed by hand. Once the feature is removed, the app comes back at the next
    boot by itself.
  - The NAC settings page (nac-appserver) runs it before it switches the app on,
    refuses, and shows the reason. For an app that was on already it shows
    "Off: clashes with ...".
  - Next to feature 02 our Wi-Fi client watch stays off as well: it could reset
    the Wi-Fi chip during their wireless session.

  Which features load such a library is read from their `uninstall.sh`. Since v2.0
  `bin/` and `payload/` are packed in a `pack.bin`, which the author's unpacker
  opens only next to the stock files of a supported firmware, so the manager
  can't look inside.

  We can't stop the author's installer when somebody runs it by hand while our app
  is on. From the next boot ours stays off.
- **Unknown releases:** the manager names the releases it was checked with and
  warns about any other.

## Testing

- Automatic tests run `nac_unchained.sh` in a local shell with a made-up package
  of the same layout. They don't run the author's scripts.
- The bench NAC has firmware 42.01.72.32, which NAC UNCHAINED doesn't support.
  Checked there on 2026-12-24: v1.6 opens, the firmware isn't recognised and the
  install is refused. The made-up package installs, retries, reports, survives a
  dropped SSH connection and is removed, with everything under `/tmp`.
- The clash checks ran there the same day on the real services, with a made-up
  feature folder: 64, 65 and 66 took our apps out and left the service alone
  afterwards, 65 brought ours back once the folder was gone, and a second
  nac-appserver refused the switch.
- The newest release was downloaded from GitHub and read by the manager.
- v2.0 was checked on a PC on 2026-12-28: its packs, opened with the files of
  44.07.33.32, still have what our clash checks look for (02, 04 and 06). It wasn't
  installed anywhere. All features together are now a 22 MB package (v1.6: 15 MB), and
  each one is unpacked in `/tmp` once more while it installs: watch the memory with 09.
- v2.1 and v2.2 were checked the same way on 2027-01-01, in the emulator VM: all packs
  open with the files of each of the four supported firmwares, with the same contents.
  Still only 02, 04 and 06 load a library into the Android Auto service. New in 10: a
  library in the navigation (`navapp.service`) and one in the car menu
  (`ovip-sys-veh-drive-app.service`), and a byte in `libAndroidAutoAppLogic.so`. None of
  it is where our apps patch: the App service changes `libAfwNavExport.so` in the
  navigation, and our Full screen doesn't run on 44.x. They weren't installed anywhere.
  To open a pack, run `_framework/nacu-open` with `qemu-arm-static` in a chroot of the
  firmware: with QEMU's `-L` alone it refuses the files.
- **Before a release** a volunteer with a supported 44.x NAC has to: install 07
  (small, no Android Auto), reboot, remove it, reboot and check it; then the same
  with 02 or 06; then update from v2.0 to v2.2; and cut the Wi-Fi during an
  install.

## Later

- **USB:** `nac_unchained.sh` has no part that needs a PC and checks for our apps
  itself. The other rules (one release at a time, free space) are still in Python.
- **The features' settings** (`config` in each feature's folder).
- **To ask the author:** a release file with a checksum; a promise to keep
  `about.txt` and the options in the table; and to keep the `LD_PRELOAD` of
  drop-ins in `/run`, as their `preload-sync.sh` already does for `/etc` and
  `/lib`. That would remove the clash with our apps.
