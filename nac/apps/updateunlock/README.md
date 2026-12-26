# Update unlock

Lets a stuck NAC install a **genuine PSA firmware update** that its own update
check would otherwise refuse. The update stays fully authentic: the signature,
file hashes and CRLs are still checked and must pass. Background and the
bench-confirmed details are in
[SECURE_TIME_UPDATE_FIX.md](../../../docs/development/SECURE_TIME_UPDATE_FIX.md).

Two independent checks block an owner on old software, and the app clears both:

1. **Expired certificate.** `libsecuUtils.so` verifies the signature as of the
   unit's *secure time* (`ERG_OVIP_SECURE_DATE_AND_TIME`). If that clock has
   drifted past the signing certificate's validity, every update looks expired.
   Fix: set the secure time to the update media's own `MediaCreationDate`, which
   is inside the certificate window by construction.
2. **Anti-rollback.** `swl-manager` compares the media version against an
   installed-version record in persistence (`ERG_OIP_SWL_VERSION_INFO`). Fix:
   set that record to the update's own version, so it reads as a same-grade
   (re)install, which every package allows. This also makes reinstalling an
   older firmware possible.

## How it runs

`start.d/45-updateunlock.sh` is started at boot by
`/Data/mnt-wt/custom/start.sh` when the app's switch is on (off by default,
like every app). It polls `/media`; when a genuine SWL update appears it backs
up the version record, lowers it and sets the secure time, then leaves the
official update to the NAC. The original record is restored from the backup, or
rebuilt from `/etc/os-release` if no backup exists.

The hook also runs as a one-shot for the manager tasks and for testing:

```
45-updateunlock.sh --scan        arm for any genuine update under /media
45-updateunlock.sh --arm DIR     arm for the update stick at DIR
45-updateunlock.sh --setver V    set the install-version record to V
45-updateunlock.sh --restore     restore the version record (backup or os-release)
45-updateunlock.sh --status      print the current version record and backup
45-updateunlock.sh --selftest    check the script can work here (exit 0 = yes)
```

## What it needs

Two libc-free ARM tools from [`nac/`](../../BUILD.md), installed in
`/Data/mnt-wt/custom/bin` with the apps:

- `nac-pclblob` reads and writes the persistence version record.
- `nac-securetime` reads and sets the secure time.

Both reach the persistence stores over D-Bus, so the hook exports
`DBUS_SYSTEM_BUS_ADDRESS`. Written for the NAC's BusyBox 1.21.1 `sh`; keep LF
line endings.

## From the PC

The manager drives the same hook from **Tasks → Apps & updates**:

- **Unlock firmware updates** — status, arm (for the inserted stick) or restore.
- **Set the secure clock** — show, or set by a date or Unix time.
- **Set the firmware version** — show, set, or restore the install-version record.
