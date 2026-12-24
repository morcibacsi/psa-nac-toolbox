# Texts

Your own words in the NAC's interface. How to use it: [TEXTS.md](../../../docs/guides/TEXTS.md).

## How it works

The interface has one Qt translation file (`.qm`) per language in
`/mnt/mmc_ovip/media/datastore/ui/HMILanguages`, on the read-only eMMC.

- The manager keeps a list of changes, reads the originals from the NAC (cached on the PC
  by SHA-256), and makes changed copies (`manager/src/nac_manager/qm.py`, `texts.py`). It
  refuses a file it can't rebuild byte for byte.
- `start.d/48-texts.sh` checks the copies and the originals by SHA-256, and bind-mounts the
  copies over the originals at the next start.
- That has to happen before the interface starts, which is earlier than the boot hook. So
  switching Texts on copies `share/texts/nac-texts.service` to `/etc/systemd/system`, once.
  It is the only file on the root filesystem. The interface doesn't depend on it, and it
  may take at most 5 seconds.

A mount takes about 50 ms, so only the files read first (the language in use, English and
one more) are mounted before the interface starts: 0.2 s on the bench. The others follow in
the background.

| Path on the NAC | |
|---|---|
| `custom/etc/texts.conf` | `ENABLED` |
| `custom/texts/set/` | the changed files, `manifest`, `rules.json` (the list of changes) |
| `custom/texts/armed` | the set and the firmware that were checked |
| `custom/texts/tries`, `failed` | starts since the interface was last seen running; why a set was switched off |
| `/run/nac-texts/` | the state and logs of this start |

`sh 48-texts.sh --status` prints the state. The head of the script describes the other modes.

## What was tried

On the bench NAC, 42.01.72.32:

- a changed English file mounted over the original, read by the scent app after it was restarted;
- the three scent names in all 31 languages, put on with the manager, through a restart: the
  start-up step ran 1.6 s before the interface, which started with the changed files.

Not tried yet: a firmware update with Texts switched on, and the interface failing to start
with changed files (only simulated in the tests). The files of the eight firmwares in the
[README](../../../README.md) have the same format, and the manager can rebuild all of them.
