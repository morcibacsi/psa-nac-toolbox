# Self-telecoding: the NAC setting its own coding zones

The NAC can change its own coding/calibration zones -- the values a diagnostic
tool or the bridge's Telecoding page writes over CAN -- with no external tester,
no seed/key, and nothing on the car's bus. It is done entirely on the NAC, with
the GENIVI persistence client library (PCL) and the Node State Manager (NSM).

This is proven for `URL_PSA` (the browser start page) and shipped as the
manager's **Browser: set start page** task. The mechanism is general to the
NAC's *secured* coding keys; URL_PSA is the one exercised end to end, including
persistence across a clean reboot (bench NAC, firmware 42.01.72.32, 2026-12-27).

Other ECUs (BSI and the rest) stay out of scope: NAC software cannot put
arbitrary frames on the car's buses, so their coding stays with the bridge,
which is on the bus.

## How coding maps to persistence keys

A coding "zone" written over CAN is stored as one or more PCL keys, and the
NAC's apps read those keys. Two files describe the mapping (in `/etc/SysCfg`,
also in the firmware extract):

- `CodingCstCodingFile.xml` -- 93 coding datagroups (zones), each with an
  address, a size (`units`) and its functions as byte ranges. Example: zone
  `0x110` "Calibration_Fct_INTERNET", 300 bytes, holds three URLs: `URL_ACCUEIL`
  at bytes 0-99, `URL_PSA` at 100-199, `URL_PROXI` at 200-299.
- `SysCfgMapCodingFile.xml` -- maps each function to the key that holds it, with
  offset, size and store. Example: `URL_PSA` -> `ERG_OVIP_URL_PSA`, `ldbid="0h"`
  (public), offset 0, size `64h` (100 bytes), store `secure`.

So the three INTERNET URLs are keys `ERG_OVIP_URL_ACCUEIL` / `ERG_OVIP_URL_PSA`
/ `ERG_OVIP_URL_PROXI` (keyIDs `0xB280` / `0xB281` / `0xB282`), each a fixed
100-byte, space-padded ASCII field in the public (`ldbid 0`) secured store,
owned by `ovip-core-ssw-diag-calibration`.

## Reading a key

A program linked against the NAC's `libpersistence_client_library.so.7` reads a
key with `pclInitLibrary(appname, PCL_SHUTDOWN_TYPE_NONE)` then
`pclKeyReadData(ldbid, key, user, seat, buf, size)`. Two conditions:

- `DBUS_SYSTEM_BUS_ADDRESS=unix:path=/run/dbus/system_bus_socket` must be set,
  or `pclInitLibrary` returns `-36`.
- The app name must own a resource table. Our own name gives `-6`; the
  browser's name `ovip-sys-brw-webbrowser` works for the INTERNET keys.

Reads are not gated: a root shell reads `URL_PSA` straight away, and the value
follows the bridge's telecoding writes at once, without a restart.

## Writing a secured key: the NSM session gate

A plain `pclKeyWriteData` on a secured coding key is refused by the secured
daemon `ssw_pers_pccl_secured_svc` with `UPDATE_NOT_ALLOWED (-9)` -- even under
the owning app name and as root. The gate is **not** the PCL app name, the Unix
user, or the process groups (tried; none of them open it).

The gate is the GENIVI Node State Manager session **`DiagnosisSession`**: the
secured daemon allows writes only while that session is **Active**. The
diagnostic stack sets it Active after a UDS `0x27` security-access unlock -- but
NSM's `SetSessionState` lets *any* client set a registered session's state (the
SessionOwner string is not enforced for `DiagnosisSession`). So we open that
window ourselves:

1. Make the session Active.
2. `pclKeyWriteData` the key.
3. Restore the session to the state it had.

No security access, no `vuc_dia`, no CAN, no tester. The write is an ordinary
`pclKeyWriteData` and persists across a clean reboot.

### NSM D-Bus interface

- dest `org.genivi.NodeStateManager`, object
  `/org/genivi/NodeStateManager/Consumer`, interface
  `org.genivi.NodeStateManager.Consumer`.
- `GetSessionState(string name, int32 seat) -> (int32 state, int32 err)`
- `SetSessionState(string name, string owner, int32 seat, int32 state) -> (int32 err)`
- Seat `1` is the driver (seat `0` answers `WrongSession`). Error code `1` is Ok,
  `6` is WrongSession. Session state `1` is Inactive (the default, which refuses
  the write) and `2` is Active (which allows it).

### The procedure, by hand

All commands need `DBUS_SYSTEM_BUS_ADDRESS` exported first:

```sh
export DBUS_SYSTEM_BUS_ADDRESS=unix:path=/run/dbus/system_bus_socket
D='dbus-send --system --print-reply --dest=org.genivi.NodeStateManager /org/genivi/NodeStateManager/Consumer org.genivi.NodeStateManager.Consumer'

# 1. remember the current state (usually 1 = Inactive)
$D.GetSessionState string:DiagnosisSession int32:1

# 2. open the write window
$D.SetSessionState string:DiagnosisSession string:nac-manager int32:1 int32:2

# 3. write the key (nac-urlpsa for URL_PSA, nac-pclblob for any key)
nac-urlpsa -w 'http://example/start' -a ovip-sys-brw-webbrowser

# 4. restore the session to what step 1 showed (e.g. 1)
$D.SetSessionState string:DiagnosisSession string:nac-manager int32:1 int32:1
```

Step 4 must run whether or not the write succeeded, so the session never stays
Active. Non-secured keys don't need any of this: they write with a plain
`pclKeyWriteData` (ConnMgr does so routinely).

## Where it lives in this repo

- `nac/apps/appserver/src/urlpsa/` -- **`nac-urlpsa`**, reads URL_PSA and, with
  `-w <url>`, writes it (validates <=100 printable-ASCII bytes, space-pads the
  100-byte field). Installed with the App service.
- `nac/tools/pclblob/` -- **`nac-pclblob`**, raw read/write of any key by
  `-l <ldbid> -k <key> -r | -w <hex>`, for other zones.
- `manager/src/nac_manager/brw_startpage.py` -- builds the one-shot
  read / activate / write / restore / read-back shell command
  (`write_command`) and parses the result. `write_command` is the canonical
  implementation of the procedure above.
- Action `browser_set_start_page` and the **Browser: set start page** task wire
  it into the manager, showing the current page and letting the user pick a
  preset or type a URL.

## Cautions

- Coding switches features on and off; a wrong value can disable a function or
  confuse other apps. Back up a key before writing it, change one at a time,
  bench only, with the user's OK.
- The INTERNET zone has three URLs in one datagroup: write only the one key you
  mean to change (`nac-urlpsa -w` touches only URL_PSA), leaving the other two.
- This path touches only the local persistence stores over PCL and NSM. It does
  not use `vuc_dia`, `vuc_sys`, `vuc_pers` or `vuc_lcevent`, and sends nothing to
  the VUC or the car.

## Appendix: building a PCL tool for the NAC

Both tools are built by `tools/build_nac.py` on the Linux build VM (see
`nac/BUILD.md`). They link against the NAC's own
`libpersistence_client_library.so.7`. The NAC's glibc is 2.18, older than the
VM's, so the programs bring their own `_start` and link no libc startup files;
the result needs only `GLIBC_2.4` symbols. `nac-urlpsa` goes further and builds
against a small stub library with the right soname, so it needs nothing from the
firmware extract -- see its source for the pattern to reuse for other keys.
