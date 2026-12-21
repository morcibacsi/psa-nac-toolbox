# PC-free NAC setup: the v1 pen-drive contract

This is the stable handoff between three programs:

- the ESP32-S3's embedded **handoff loader** (the only part that is flashed);
- the NAC's permanent **USB updater**;
- the **manager**, which prepares a FAT32 pen drive.

The setup is applied **once**, by the loader. After that the USB updater does
everything, with its normal `nac-release-*` and `nac-update-*` files. It never
looks at `nac-setup/`, so a setup drive left in the car changes nothing. The
ESP32 doesn't deliver the loader to a NAC that has the USB updater and no
pending setup, so it can be plugged in again, for example as a shell relay. A
setup that failed is still pending. To repeat a finished setup, build the ESP32
firmware with `-DSETUP_HANDOFF_FORCE=1`: it installs all of the bundle, also
over newer apps.

The manager and the installer may change together. The outer envelope and the
few facts below are versioned and should not need to change.

## Drive layout

The whole envelope is inside one folder the old USB updater ignores, so the
loader and updater cannot both act on it.

```text
<stick>/nac-setup/
    FORMAT          exactly: 1
    SHA256          SHA-256 of setup.tar.gz, 64 lowercase hex digits
    setup.tar.gz    the manager-built bundle
```

Only FAT16/FAT32 drives mounted by the NAC under `/media/<UUID>` appear. The
NAC mounts them read-only; the result is written by temporarily remounting it
read-write, as the existing updater does.

The loader checks the format, SHA-256 and gzip integrity before copying the
archive to persistent storage. It never runs anything from the drive. The
archive is expanded in:

```text
/Data/mnt-wt/custom/.nac-handoff/work/setup/
```

## Inside setup.tar.gz

All entries are regular files in directories. Paths are relative and contain no
`..`.

```text
run.sh                 entry point, run with sh
updater.sh             the USB updater to install (start.d/40-usbupdate.sh)
merge_conf.awk         updates KEY=value settings without replacing other keys
boot/start.sh          /Data/mnt-wt/custom/start.sh custom boot runner
boot/nac-custom.service  systemd unit that runs the boot runner
nac-update-<app>-<version>.tar.gz
                       selected apps at the archive root, in the normal USB update package format
profile/FILES          optional: one CUSTOM-relative config path per line
profile/<rel>          for every path in FILES: only the lines to change
```

The root app packages never include `usbupdate`: the updater is installed separately
from the top-level `updater.sh`, after its self-test.

All packages carry one version: the release the manager came with, or 0 when it
runs from a checkout. The updater refuses a release older than an installed app,
so this number must not be higher than the next release's.

`run.sh` is called by the loader with these variables:

```text
NAC_SETUP_DRIVE=<stick mount>            e.g. /media/1234-ABCD
CUSTOM=/Data/mnt-wt/custom               (overridable for tests)
STATE=/tmp                               (overridable for tests)
LOGDIR=/tmp/nac-custom                   (overridable for tests)
ROOTFS=                                  (only tests set this; empty means live root)
```

It installs `updater.sh`, the boot runner and
the systemd hook, applies the packages and profile, starts the installed apps,
and starts the updater detached. It creates `retire` in the extracted directory
only after the updater is running. The loader exits 0 only when both the exit
status and `retire` confirm this.

If the bundle can't be applied, `run.sh` exits non-zero without `retire`, and
starts the updater again if one was running before.

## Settings profile

The manager writes `profile/FILES` with paths relative to `/Data/mnt-wt/custom`,
for example `etc/topswipe.conf`, and a same-named patch file containing only
the selected `KEY=value` lines. The updater runs `merge_conf.awk` against the
installed config: lines for selected keys (including all lines of a repeated
key such as `MAP`) are replaced, unselected lines and comments stay, and
missing selected keys are appended. A config that changes is first kept
as `<file>.nac-profile.bak`. With no existing config, the patch becomes the
whole file and the app's defaults fill the rest.

The merge comes before the apps are started, so they start with the new
settings. Values are validated by the manager's existing
settings code before the drive is written. The profile only changes values
explicitly present in the manager's profile file.

## Trust and recovery

The bundle is trusted root input, just like existing `nac-update-*.tar.gz`
packages. SHA-256 catches damaged or incomplete copies; it is not a signature.
Do not accept a stick from an untrusted source.

Package installation, updates, backups and app records stay in the USB
updater. The loader only validates the envelope, extracts it on `/Data`, calls
`run.sh`, and checks the explicit takeover confirmation. After a successful
handoff it removes its boot launcher and exits. It writes every failure to
`nac-update-result.txt` on the drive; plugging the drive in again retries.

On a NAC that never had the boot runner, the loader doesn't survive a restart
before the drive is plugged in, because `run.sh` installs the boot hook. Plug
the ESP32 in again then.

The permanent updater keeps the existing packages in the top folder working.
Its drive lock is shared with the loader (the loader includes `usbupdate` in
its process command line, so older updaters also treat it as a live owner of
`/tmp/nac-usbdrive.lock`).
