# Installing updates after the signing certificate expires

## The problem

Owners on an old firmware can be unable to install a genuine PSA update: the
update is rejected because its **code-signing certificate has expired**, leaving
them stuck with bugs an update would fix.

The update itself is fine. Its signature, its per-file hashes and its CRLs are
all still valid and are still checked. The only thing that fails is the
certificate's *validity window*, and only because of **when** the NAC thinks it
is.

## Why it fails (from the firmware)

The update verifier is `/usr/lib/libsecuUtils.so`, driven by `swl-manager`.
The signed package header is `MediaHeader/MediaVersion.ini` (an S/MIME CMS
message); `MediaVersion.ini` carries `HashListChecksum`, which pins
`HashList.ini`, which in turn holds the hash of every package. Decompiling the
verify path (`secVerifySignature` -> internal setup -> the `CMS_verify` call)
shows the certificate chain is checked **as of a time the code reads from
persistence**, not the live clock:

```c
local_848 = 0;
if (pkim_crlGetSecureTime(&local_848) == 1) {            /* trusted time */
    param = X509_VERIFY_PARAM_new();
    X509_VERIFY_PARAM_set_time(param, local_848);        /* verify AS OF that time */
    X509_STORE_set1_param(store, param);
    X509_STORE_set_flags(store, 4);  /* X509_V_FLAG_CRL_CHECK      */
    X509_STORE_set_flags(store, 8);  /* X509_V_FLAG_CRL_CHECK_ALL  */
    CMS_verify(cms, NULL, store, content, out, flags);
} else {
    /* "Cannot obtain secure time, unable to verify certificates" -> abort */
}
```

`pkim_crlGetSecureTime()` reads a **4-byte little-endian Unix timestamp** from
the persistence key **`ERG_OVIP_SECURE_DATE_AND_TIME`** (`ldbid` 0, the public
database) and uses it unchanged — there is **no monotonic check** on read. If
the value can't be read, verification is aborted (it fails closed). So:

- If secure time is **past** the signing cert's `notAfter`, the cert is expired
  at verify time and `CMS_verify` fails. For `42.01.72.32` the NAC cert
  (`CN=Continental / NAC / 1`) is valid **2019-11-13 -> 2022-11-13**, so any unit
  whose secure time has advanced past 2022-11-13 rejects it.
- It is **not** the RTC/wall clock: rolling the displayed clock back does
  nothing. Only `ERG_OVIP_SECURE_DATE_AND_TIME` matters.

The same code and key are present in all eight firmwares examined (42.0x and
44.0x), so the fix is version-independent.

### Where secure time comes from

`/usr/bin/SecureDateAndTime` (`ovip-core-ssw-security-sdat.service`) writes the
key from GPS, CAN and the RTC, and refuses time that moves **backwards** ("the
current received GPS time is in the past!"). That forward-only guard is in the
service, not in the stored value or the verifier — so a direct persistence write
can still set any value, and the service will push it forward again at the next
GPS/CAN sync.

## The universal fix

Set secure time to the **update media's own creation time**, read from the stick
that is being installed. Every package carries it, so nothing has to be looked
up per update:

- `MediaCreationDate=YYYYMMDDHHMMSS` — a plaintext line in `MediaVersion.ini`.
- the CMS `signingTime` signed attribute in `smime.p7s` (tamper-evident).

Both are inside the signing certificate's window by construction (PSA signed the
media while the cert was valid) and are contemporaneous with the CRLs shipped on
the media, so the mandatory CRL check passes at that time too. For
`42.01.72.32`: `MediaCreationDate=20200323134659` (2020-03-23), `signingTime`
2020-03-24, both well inside 2019-11 -> 2022-11.

This keeps the authentication intact: the signature, hashes and CRLs are still
verified and must pass. Only the "as of" date is corrected to when the package
was genuinely valid.

## The tool: `nac-securetime`

An on-demand program (`nac/tools/securetime/`), built and installed to
`/Data/mnt-wt/custom/bin/` like the others. Like `nac-urlpsa` it is dynamically
linked against the NAC's own persistence library and carries no libc.

```
nac-securetime -g                     print the current secure time
nac-securetime -d YYYYMMDDHHMMSS       set it from a MediaCreationDate (UTC)
nac-securetime -s UNIXSECONDS          set it from a Unix timestamp
nac-securetime -n -d YYYYMMDDHHMMSS    show what would be written, write nothing
nac-securetime -a APP ...              persistence client name (see below)
```

It needs `DBUS_SYSTEM_BUS_ADDRESS=unix:path=/run/dbus/system_bus_socket` (an SSH
shell lacks it; `pclInitLibrary` then fails with -36).

The manager's Dashboard shows the current value (`Secure time`), read with `-g` when it
connects. If the program isn't installed, it runs a copy from `/tmp`, sent over SSH.

## The procedure

On the NAC, right before starting the official update:

```sh
export DBUS_SYSTEM_BUS_ADDRESS=unix:path=/run/dbus/system_bus_socket
/Data/mnt-wt/custom/bin/nac-securetime -g                 # current value
systemctl stop ovip-core-ssw-security-sdat.service        # stop the time service
# read the update's own creation date and apply it:
/Data/mnt-wt/custom/tools/swl-time-fix.sh -y /media/<stick>
```

`swl-time-fix.sh` (`nac/tools/securetime/`) finds `MediaHeader/MediaVersion.ini`
on the stick, extracts `MediaCreationDate`, stops `SecureDateAndTime` (with
`-y`), sets secure time with `nac-securetime -d`, and prints the before/after
values. Then start the official update before any time re-sync.

## Confirmed on a bench unit (2026-12-21)

**Writing works with the default client name.** On a 42.x bench unit
(firmware "WAVE_W4_NAC"), `nac-securetime` under the default browser name
(`ovip-sys-brw-webbrowser`) both read and **wrote** `ERG_OVIP_SECURE_DATE_AND_TIME`:
`-s` returned success, and a read-back in a fresh process (a new
`pclInitLibrary`) showed the written value, so it reached the shared public
database the verifier reads, not a per-process cache. No owner-specific client
name (`-a`) was needed. The original value was restored afterwards. For
reference, the other readers/writers of the key are `SecureDateAndTime`,
`libsecuUtils.so`, `GenKit`, `NavKitApp`, `TsmMiddleware` and
`libCeaOvipSecurityProvider`.

**`sdat` did not overwrite it quickly.** With `ovip-core-ssw-security-sdat.service`
active, the written value was still in place 8 s later (the bench had no GPS/CAN
time event in that window). Stopping `sdat` (`swl-time-fix.sh -y`) before an
update is still recommended, because a GPS fix or CAN time can arrive at any
moment and push the value forward.

## Still to confirm on a bench unit

1. **End-to-end update.** The remaining proof is running a real PSA update with
   the rolled-back time in place and seeing `swl-manager` accept it (no expired
   / not-yet-valid error).
2. **When the verify runs.** Confirm whether `swl-manager` validates the media
   in the normal running system (`validate-media=2` by default) or only in the
   dedicated SWL boot. The persisted key survives a reboot either way; the point
   of stopping `sdat` is to keep it from being overwritten before the verify.
3. **CRL validity.** Using `MediaCreationDate` (not the cert `notBefore`) keeps
   the media's CRLs valid at the chosen time; verify no "CRL has expired / not
   yet valid" error appears in the DLT log during the update.

## On-device app and manager task

Both fixes are packaged as the **"Update unlock"** NAC app
(`nac/apps/updateunlock/`), a switched app (off by default, enabled from the NAC
settings page like the others). When enabled, its boot hook
`start.d/45-updateunlock.sh` watches `/media`; when a genuine PSA SWL update
appears it backs up the install-version record, sets the secure time to the
update's `MediaCreationDate` (stopping `sdat`), and sets the record's version to
the update's own version so it reads as a same-grade reinstall. The original
record is restorable from the backup (kept under `/Data/mnt-wt/custom/state/`),
or rebuilt from `/etc/os-release` if none exists. It runs entirely on the NAC;
no PC is needed at update time.

The hook's subcommands (`--status`, `--scan`, `--arm DIR`, `--restore`,
`--selftest`) are also driven, for testing with a PC connected, by the manager
tasks (in the Apps & updates group): **Unlock firmware updates** (status / arm
/ restore), and the lower-level **Read or set the secure clock** (show / set by date or
Unix time, via `nac-securetime`) and **Read or set the firmware version**.
The latter reads the stored version directly with `nac-pclblob -r`, using
the installed tool or a temporary copy in `/tmp` supplied over SSH. Only set
and restore require the Update unlock hook.

When connected, opening either task reads the current value. Choose **Show**
and press **Read current** to refresh it without changing the NAC or losing
your edits. The clock shows UTC and Unix seconds. The version is the stored
install version, which can differ from the running firmware.

The clock task uses the installed reader or a temporary copy in `/tmp` supplied
over SSH. It checks that the clock can be read before stopping synchronization.
Enter a valid UTC date in 1970–2037 or Unix seconds from 0 to 2147483647.
Each of the four version components must be in the range 0–255.

## Build

`nac-securetime` is wired into `nac/Makefile`, `nac/nac_payload.py` (as a
`TOOLS` entry) and the host test `test_securetime`. Build and install with
`python tools/build_nac.py` on the Linux build machine, from a clean committed
tree (it regenerates `nac/prebuilt/` and `nac/manifest.json`). Until then the
`manager/tests/test_nac_src.py` checks that compare the manifest to the sources
fail by design. See `nac/BUILD.md`.

## Downgrading to an older firmware

The certificate/secure-time gate above is only one of two independent checks an
update must pass. The second is `swl-manager`'s **anti-rollback** gate, and it is
separate: a downgrade needs *both* the secure time rolled into the old
firmware's certificate window *and* this version gate satisfied.

### How the gate works

`swl-manager` compares the media version against an **installed version it keeps
in its own persistence** (not computed from the running system). It then logs
one of `Upgrade allowed` / `Samegrade allowed` / `Samegrade NOT allowed` /
`Downgrade NOT allowed`, and only skips the check entirely when the media's
ordering script carries the command token `ALLOW_DOWNGRADES` (or
`ALLOW_SAMEGRADES` for a reinstall).

That token route is a dead end for us: the ordering script lives in
`Firmware/FirmwareList.ini`, which is hash-pinned in the signed `HashList.ini`
(itself pinned in the CMS-signed `MediaVersion.ini`), so it can't be added
without the signing key. Every genuine package ships `ALLOW_SAMEGRADES` but not
`ALLOW_DOWNGRADES`.

### The persistence route (bench-confirmed read/write)

The installed version the gate reads is in `swl-manager`'s own local persistence:

- PCL client name: **`swl-manager`**
- Logical database: **`0xff`** (the app's local DB, *not* the public DB that
  secure time uses)
- Key: **`ERG_OIP_SWL_VERSION_INFO`**
- Record: **231 bytes**, validated on read only by its size and `byte[0] == 1`
  (no checksum). The four version bytes appear **twice**: at offsets **5..8**
  and **9..12** (platform vs product version). On a 42.01.72.32 unit both read
  `[42, 1, 72, 32]`.

Lowering those bytes makes a genuine older package compare as an upgrade, with
the signed media untouched. `nac-pclblob` (nac/tools/pclblob/) reads and writes
this record:

```sh
BUS=DBUS_SYSTEM_BUS_ADDRESS=unix:path=/run/dbus/system_bus_socket
$BUS nac-pclblob -r                 # read (defaults: swl-manager, 0xff, the key, 231 bytes)
$BUS nac-pclblob -w <231-byte-hex>  # write the record back
```

On a 42.01.72.32 bench unit this was confirmed end to end: the record read back
as the 231-byte struct with the version at offsets 5..8 and 9..12, a write of a
zeroed-version copy returned `PCLBLOB_WROTE=231` and read back exactly, and the
original was restored. So the write access is real under the default client
name; no owner-specific `-a` was needed.

### Still unconfirmed

Writing the key is proven; an actual downgrade is not. The remaining unknowns,
all needing a real update run:

1. **The gate actually passing.** Confirm `swl-manager` logs `Upgrade allowed`
   for an older package once the version is lowered, and installs it.
2. **A second version check.** `swl-manager` also has a path logging
   `Incompatible versions ... max allowed:` (reading a larger ~1304-byte record)
   that may gate independently.
3. **Lower-level checks.** Hardware compatibility
   (`SIZ3_INCOMPATIBLE_VERSION_WITH_HW`), the rollback list
   (`ERG_OIP_SWL_ROLLBACK`) and per-package `opkg` version checks
   (`--force-downgrade`) may each still apply.

## See also

- `docs/research/FIRMWARE_FILES.md` — the patched firmware files and layout.
- `docs/research/NAV_MAPS.md` — the map packages use the same signed-hash-list
  scheme (a separate `.p7s` over `files.sha256sum`).
