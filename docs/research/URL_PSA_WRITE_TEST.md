# Bench test: writing URL_PSA from the NAC

Can the NAC set its own start-page URL (`ERG_OVIP_URL_PSA`) in persistence, so
the manager could point the browser at the Toolbox page and restore the factory
value, with no external CAN interface? Reading the key already works
(`nac-urlpsa`); **writing it has never been tried.** This is the "first write
test" of [SELF_TELECODING.md](SELF_TELECODING.md) (route 1, `pclKeyWriteData`),
for one harmless key the bridge can always restore.

Run every step and record what it prints. **Stop and report** at the first step
that fails or is refused; do not go on to a reboot after a failed write.

## Result (2026-12-27): write refused, route 1 closed for this key

Ran steps 0–2 on the bench NAC from the laptop (`192.168.2.25:2222`;
`nac-pclblob` copied to `/tmp` from `nac/prebuilt/`, hash verified, removed
afterward). **The write is refused, so steps 3–5 were not run and nothing on the
unit changed.**

- **Step 1 — read (ORIG).** 100 bytes, stable across two reads. The record is
  **space-padded (`0x20`), not zero-padded**, as this doc anticipated, so a
  verbatim write-back is the right permission probe. Current value is the
  bridge *loader*, not the factory page:
  ```
  data:text/html,<body onload=H='0xc0a8640f';eval(System.Settings.Value('L'))>
  ```
  (`0x c0 a8 64 0f` = 192.168.100.15, the bench bridge.) ORIG hex:
  ```
  646174613a746578742f68746d6c2c3c626f6479206f6e6c6f61643d483d2730786330613836343066273b6576616c2853797374656d2e53657474696e67732e56616c756528274c2729293e202020202020202020202020202020202020202020202020
  ```
- **Step 2 — write ORIG back (same bytes).** Refused under **both** client names;
  the follow-up read equals ORIG each time, so no change:

  | `-a` client name | result |
  |---|---|
  | `ovip-sys-brw-webbrowser` (the working reader) | `PCLBLOB_ERROR=pclKeyWriteData returned -1` |
  | `ovip-core-ssw-diag-calibration` (the key's owner) | `PCLBLOB_ERROR=pclKeyWriteData returned -1` |

**Conclusion.** Route 1 (`pclKeyWriteData` from a locally-run client) is **closed
for `ERG_OVIP_URL_PSA`** under either identity available on the NAC — even
writing the identical bytes. The secured plugin
(`/usr/lib/pcl-plugin-secured.so` → `ssw_pers_pccl_secured_svc`) does not grant
write for this key to either name. So the manager cannot set the start page this
way; URL_PSA still has to go through the bridge's telecoding, or another route
(2 or 3) in [SELF_TELECODING.md](SELF_TELECODING.md). **Confirmed by the DLT
capture below (2026-12-27):** the secured daemon returns `UPDATE_NOT_ALLOWED
(-9)` for this key — it is write-protected in the secured container, not a
group/credential problem.

`-1` is the daemon's generic persistence failure, so it does not by itself prove
*access denied* vs. another refusal. To get the daemon's own reason (the
`ACCESS_DENIED` / group strings), capture the DLT log across a write attempt
(loopback firewall rules for port 3490, see `ANDROID_AUTO.md`). Not yet done.

The steps below are the original plan, kept for reference; they are moot unless a
writable route for this key is found.

## Follow-up (2026-12-27): the refusal is a group-credential gate, not a closed key

> **Superseded by the DLT capture below (2026-12-27).** This section's group
> theory was tested on the bench NAC and is wrong. On this unit `persrw_pb` and
> `persistency` are both GID 0, the real writer `DiagCalibration` runs as plain
> root with supplementary group 0 only (its `restrict.conf` SupplementaryGroups
> is not in effect here), and a root SSH shell already has group 0. Running
> `nac-pclblob --groups` (tested with both `10055,10569,10501,10222` and `0`)
> still fails identically — the daemon returns `UPDATE_NOT_ALLOWED`, which is a
> per-key policy, not an access-denied-by-group. The analysis below is kept as
> the reasoning that led to the capture.

After the write test, two things were checked: whether the NAC emulator can
reproduce it, and *why* the daemon returns `-1`. The firmware extract
(`42.01.72.32_NAC-r0_extracted`) answers the second.

### The emulator can't model this (so it is not a test bed for this key)

`psa-nac-emulator` starts only a private D-Bus, the virtual BSI and
`SensorFramework` under QEMU — none of the persistence stack. Running
`nac-pclblob -r` and `nac-urlpsa` inside firmware 42.01.72.32's SensorFramework
namespace (the same nsenter + qemu-arm-static path `emulator_signals.py` uses)
returns `pclInitLibrary failed: -36`: PCL can't come up because `pas-daemon`
(`org.genivi.persistence.admin`), the five `ssw_pers_pccl_*` services and
`NodeStateManager` aren't running, and the `/Data/mnt-wt` persistence partition
— which holds the resource tables and the secured store — isn't in the rootfs
extract at all (`pas-daemon` even `Wants=Data-mnt-wt.service`). So the emulator
can neither read nor write URL_PSA; it does **not** behave like the real NAC,
and per the gate it can't test a write route for this key without first building
a whole persistence subsystem with a provisioned store.

### Why `pclKeyWriteData` returned `-1` as root

`ssw_pers_pccl_secured_svc` gates access **by the caller's Unix group**, not by
the PCL application-name string. Its strings show per-key `SecuredGroup`s with
access bits and the peer's identity taken from the connection
(`fd=<..> user=<..> group=<..> mode=<..> -> ACCESS_DENIED`,
`getpwuid`/`getgrgid`/`pccl_utils_getMyGroupName`). Public secured data (ldbid 0,
where URL_PSA lives) is read-write to group **`persrw_pb` (GID 10055)** and
read-only to `pers_pb`/`persistency`.

The decisive comparison — both services run as **uid 0** (`stdOVIPuser`), so uid
is not the difference:

| Service | `SupplementaryGroups` | URL_PSA |
|---|---|---|
| `ovip-sys-brw-webbrowser` (the working **reader**) | `graphic video persistency root` | read only — **no `persrw_pb`** |
| `ovip-core-ssw-diag-calibration` = `DiagCalibration` (owner/**writer**) | `graphic video persistency persrw_pb` | read **and write** |

`DiagCalibration` writes these keys with the *same* API `nac-pclblob` uses
(it imports `pclInitLibrary`/`pclKeyGetSize`/`pclKeyReadData`/`pclKeyWriteData`).
So the read worked under the browser identity because it is in a read group; the
write failed because the **root SSH shell `nac-pclblob` ran in is not a member of
`persrw_pb`**, and the `-a ovip-core-ssw-diag-calibration` retry changed only the
PCL name, not the process's groups, so it was denied for the same reason. The 18
services that carry `persrw_pb` are exactly the coding/calibration writers
(calibration, telecoding, plf-coding, diagnosis, nav-diag, display-config/manager,
window-manager, sem, positioning, cea, conn).

### The route-1 retry to try on the NAC (with the user's OK)

Run the writer with `persrw_pb` (10055) and `persistency` (10569) in its
supplementary groups — the credential set `DiagCalibration` uses. uid can stay 0;
only the group set needs fixing, so `nac-pclblob` now takes a `--groups` option
that calls `setgroups` before the PCL calls — run it (as root):
`nac-pclblob --groups 10055,10569,10501,10222 -l 0 -k ERG_OVIP_URL_PSA -w <ORIG>`
(persrw_pb, persistency, graphic, video — the set `DiagCalibration` carries).
The safe probe is still the ORIG write-back (no net
change): if it now returns `PCLBLOB_WROTE=100`, the group theory is proven and
the Toolbox value / factory restore in steps 3-5 become reachable by route 1.
To confirm the reason independently, capture DLT across one write attempt and
look for the `ACCESS_DENIED` / group line from `ssw_pers_pccl_secured_svc`.

This section is analysis from the firmware extract and one emulator read attempt;
nothing new was written to the NAC.

## DLT capture (2026-12-27): the daemon returns UPDATE_NOT_ALLOWED

Ran one ORIG write-back (no net change) under `-a ovip-core-ssw-diag-calibration`
with `dlt-receive` capturing live on the bench NAC (loopback port 3490 opened and
then restored, per `ANDROID_AUTO.md`). The secured daemon logged the write and
its own reason:

```
SCRD 025- log error V 4 [[SSW][Pers][PCCL][Svc][secured]:
  pcclSvc_MT_execUpdateReqAndReply : write keyID=<0xB281> size=<100>...<-9> <UPDATE_NOT_ALLOWED>]
```

`0xB281` is URL_PSA's custom id (`0x0100b281`). Immediately around it, `PERS
PCOM`/`PADM` show our process registering with PersAdmin as AppName
`ovip-core-ssw-diag-calibration` — so the `-a` name *was* honoured and the request
*did* reach the daemon; it was rejected on the key's own policy, not on the
caller's identity or Unix groups. For contrast, ConnMgr (`CMAP CMAL`) writes
other, non-secured keys in the same capture and gets the byte count back
(`pclKeyWriteData for ERG_OVIP_CONNECTIONMGR_* returned 8`), so writes work in
general — it is this key specifically that is blocked.

**Conclusion (final for route 1).** `ERG_OVIP_URL_PSA` is marked
**`UPDATE_NOT_ALLOWED` (-9)** in the secured container: `ssw_pers_pccl_secured_svc`
refuses `pclKeyWriteData` for this key regardless of the PCL application name or
the caller's Unix groups. The `--groups` option added to `nac-pclblob` is correct
code, but it does not help here (verified on the NAC: `--groups
10055,10569,10501,10222` and `--groups 0` both still return the same `-9`). A
legitimate write has to go through the diagnostic/telecoding path that is allowed
to update secured coding — route 2 or 3 in
[SELF_TELECODING.md](SELF_TELECODING.md) — not a bare `pclKeyWriteData`.

## The key

| | |
|---|---|
| Key | `ERG_OVIP_URL_PSA` |
| Custom id | `0x0100b281` |
| Logical database (ldbid) | `0` (public) |
| Size | 100 bytes, zero-padded |
| Storage type | `secure` (via `/usr/lib/pcl-plugin-secured.so` -> `ssw_pers_pccl_secured_svc`) |
| Owner | `ovip-core-ssw-diag-calibration` |
| Read tested under client name | `ovip-sys-brw-webbrowser` |

The reader name grants **read**; **write** grant is separate and unknown. The
secured daemon enforces access (`ACCESS_DENIED` / `access denied` strings, by
group), so a write under the browser name may be refused even though reads work.
That is exactly what step 2 tests. Secure *time* (`ERG_OVIP_SECURE_DATE_AND_TIME`,
also ldbid 0) was writable under this name on a 42.x bench, but it is a different
key with its own access rules, so it does not settle this one.

## Known values (100 bytes each, zero-padded)

- **Factory default** `file:///usr/share/brw/local/index.html`
  ```
  66696c653a2f2f2f7573722f73686172652f6272772f6c6f63616c2f696e6465782e68746d6c0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000
  ```
- **Toolbox start page** (the value we would set) `file:///Data/mnt-wt/custom/share/appserver/nac-page.html`
  ```
  66696c653a2f2f2f446174612f6d6e742d77742f637573746f6d2f73686172652f6170707365727665722f6e61632d706167652e68746d6c0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000
  ```

Do **not** rely on these for the restore: step 1 saves the unit's own current
bytes and step 5 writes those back verbatim, which sidesteps any space-vs-zero
padding difference between what is stored and what a read returns.

## Prerequisites

- The NAC is on the laptop's network with SSH up (Dropbear, port 2222, root, no
  password). Set `NAC` below to its address.
- `nac-pclblob` is on the NAC at `/Data/mnt-wt/custom/bin/nac-pclblob` (manager
  payload; it is also in `nac/prebuilt/`). Step 0 checks it.
- The bridge is reachable as a fallback to restore the value over telecoding.

All `nac-pclblob` calls need the D-Bus address and must override its version-key
defaults (name, ldbid, key, size). Shell variables for the repeated parts:

```sh
NAC=192.168.x.x          # the NAC on the laptop's network
S="ssh -p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null root@$NAC"
BUS="DBUS_SYSTEM_BUS_ADDRESS=unix:path=/run/dbus/system_bus_socket"
PB="/Data/mnt-wt/custom/bin/nac-pclblob -a ovip-sys-brw-webbrowser -l 0 -k ERG_OVIP_URL_PSA"
```

## Steps

**0. Tool present, D-Bus reachable.**
```sh
$S "ls -l /Data/mnt-wt/custom/bin/nac-pclblob"
```

**1. Read and save the current 100 bytes.** Keep this output; it is the restore
source. Also compare it with the human-readable read for a sanity check.
```sh
$S "$BUS $PB -r -n 100"        # expect PCLBLOB... hex, 100 bytes -> save it as ORIG
$S "$BUS nac-urlpsa"           # same URL in readable form
```
Record the hex as `ORIG`. Compare the decoded text with what the **bridge**
reads for URL_PSA; note whether they match byte for byte.

**2. Write the same bytes back (the real permission test).** This changes
nothing but proves whether a write is allowed. Put ORIG from step 1 in place of
`<ORIG>`.
```sh
$S "$BUS $PB -w <ORIG>"        # expect PCLBLOB_WROTE=100
$S "$BUS $PB -r -n 100"        # must equal ORIG
```
If this returns an error or a non-zero `pclKeyWriteData` code (e.g. access
denied), **stop here and report it.** Route 1 is then not open for this key under
this client name; the next thing to try would be the owner name
`ovip-core-ssw-diag-calibration` (`-a`), but discuss before doing that.

**3. Write the Toolbox start page.**
```sh
$S "$BUS $PB -w 66696c653a2f2f2f446174612f6d6e742d77742f637573746f6d2f73686172652f6170707365727665722f6e61632d706167652e68746d6c0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000"
$S "$BUS $PB -r -n 100"        # must equal the Toolbox hex above
$S "$BUS nac-urlpsa"           # must read file:///Data/mnt-wt/custom/share/appserver/nac-page.html
```
Also read URL_PSA from the **bridge** and note whether it sees the new value.

**4. Reboot and re-read.** Use the manager's reboot (CLAUDE.md), then wait for
SSH to come back.
```sh
$S "sync; setsid sh -c 'sleep 2; $BUS /sbin/reboot >/tmp/nac-reboot.log 2>&1; echo rc=\$? >>/tmp/nac-reboot.log' </dev/null >/dev/null 2>&1 &"
# wait ~1-4 min, then:
$S "uptime; $BUS $PB -r -n 100"   # does the Toolbox value survive the reboot?
```
Record whether the value persisted, and whether the browser actually opens the
Toolbox page. Watch for the calibration service re-asserting its own copy: if the
value reverts on its own after a reboot or after a delay, note when.

**5. Restore the original and verify.**
```sh
$S "$BUS $PB -w <ORIG>"
$S "$BUS $PB -r -n 100"           # must equal ORIG again
```
Then reboot once more (step 4's command) and re-read to confirm the factory value
is back and stable. If any write failed to restore, set URL_PSA from the bridge's
telecoding as the fallback.

## What to record for each step

- The exact command output (the `PCLBLOB_*` lines and return codes).
- For steps 1, 3, 4, 5: the NAC read, the bridge read, and whether they agree.
- Whether the value survived each reboot, and any sign of it being overwritten.
- Any `access denied` / error text verbatim.

## If it works

Then the manager can offer "set the start page to the Toolbox page" and "restore
the factory page" as a task, writing `ERG_OVIP_URL_PSA` through `nac-pclblob`
(off by default, like every feature). Fold the confirmed result and the client
name that worked back into [SELF_TELECODING.md](SELF_TELECODING.md).
