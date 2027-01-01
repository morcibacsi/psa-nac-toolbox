# The App service (nac-appserver): design

`nac-appserver` is a small C service on a rooted NAC that speaks the bridge's own protocol on
`127.0.0.1`. It lets Connected Apps start without waiting for the bridge's Wi-Fi, keeps the NAC's
settings page, and keeps the dashboard alive when the bridge is offline. It is one half of a design that
spans two repos: this one and the bridge firmware
(PSAVanCanBridgeNext, `C:\GIT\espidf\PSAVanCanBridgeNext_github_build`). It grew out of
[IDEAS.md](IDEAS.md) idea 18.

What each piece does day to day is in [nac/BUILD.md](../../nac/BUILD.md) (the `nac-appserver` row) and in
the source comments; this note is the design and the reasons.

## The shape of it

1. **The same loader on every NAC.** The browser's loader (v4) tries `ws://127.0.0.1:<port>` first, then
   the bridge. A stock NAC refuses the local port at once, so nothing changes for its user, who never has
   to know whether the NAC is rooted.
2. **On a rooted NAC the service answers that local port.** It serves the web app from its own copy,
   keeps that copy fresh from the bridge, relays the app's API calls to the bridge over Wi-Fi (and says
   "bridge offline" when it can't be reached), and decodes car data from the CAN frames the NAC receives.
3. **The web app lives on the bridge's littlefs, not in its firmware** (bridge repo). The firmware keeps
   only the bootloader, a small `/update` page and the transfer code, so a firmware update never depends
   on the app, and one release zip updates both (app first, firmware last: one restart).
4. **A missing app is reported, not retried forever:** "open `http://<bridge>/update`".

The NAC page (the settings page) rides on the same service and loader; its own design is
[NAC_SETTINGS_PLAN.md](NAC_SETTINGS_PLAN.md).

## Rules the design keeps

- **The service trusts only the bridge named in URL_PSA.** Neither side has a login, and any page in the
  NAC's browser can open `ws://127.0.0.1:18300`. So the service never accepts an uploaded app: it
  downloads only from the bridge in the NAC's start-up URL (URL_PSA), which only CAN diagnostics can
  write (the bridge's `nacUrl` action), never a web page. A request from the app can only say "check the
  bridge now", with no address.
  - **One exception, granting no trust:** when the start-up URL names no bridge (the NAC page is the
    start page), the service says hello to a bridge at the Wi-Fi's gateway, so the bridge's `/nac` learns
    the NAC's address. It downloads nothing from there and relays nothing to it.
- **No signing, for now.** It adds nothing while the bridge itself takes unsigned firmware over
  `POST /api/update`. Add it if bridge firmware updates become signed, if the service ever accepts
  bundles from another source, or if the service gains powerful NAC controls (coding keys, HMI screens).
- **Check on upload, not while serving.** Unpack while receiving, compare SHA-256 and size with the
  manifest, write to a temporary name, rename only when everything matches. A power cut leaves the old
  copy working.
- **Versions are explicit.** A bundle's `bundleId` is the first 32 hex digits of the envelope's SHA-256;
  the firmware and the service report an API version. A mismatch is shown, never guessed.
- **On the NAC, read `vuc_spy`, never `vuc_can`.** A second reader on `vuc_can` takes frames away from
  SensorFramework ([CAN.md](../research/CAN.md)). Never write to `vuc_sys`, `vuc_pers`, `vuc_dia` or
  `vuc_lcevent`.

## Port 18300

Checked free on the bench NAC: nothing listens on it, no firmware config names it, and it is below the
kernel's ephemeral range (`32768 61000`) and off WebKit's blocked-port list. The firewall accepts
everything on `lo` both ways, and a closed local port is refused at once.

**The firewall's OUTPUT chain drops everything off `lo` except destination ports 80 and 443** (plus DNS,
DHCP, 8883). So the bridge must keep serving on port 80, and the service's own connection to the bridge
uses port 80 too.

## Reading the start page (URL_PSA)

The service needs the bridge's address, which is the NAC's start-up URL, `URL_PSA`.

- **Where it lives:** the resource table (`resource-table-cfg.itz`) lists `ERG_OVIP_URL_PSA` as a
  `secure` key (custom ID `0x0100b281`, 100 bytes), owned by `ovip-core-ssw-diag-calibration`. It is not
  in the plain stores; the `secure` PCL plugin asks the daemon `ssw_pers_pccl_secured_svc` over message
  queues. There is no D-Bus getter.
- **How to read it:** the NAC's own persistence client library —
  `pclInitLibrary("ovip-sys-brw-webbrowser", 0)` then
  `pclKeyReadData(0 /* public */, "ERG_OVIP_URL_PSA", 0, 0, buf, ...)` — returns the 100 bytes,
  space-padded. It follows the bridge's `nacUrl` action at once, with no restart; the factory URL means
  "no bridge".
  - `DBUS_SYSTEM_BUS_ADDRESS=unix:path=/run/dbus/system_bus_socket` must be set (an SSH shell lacks it;
    without it `pclInitLibrary` returns -36).
  - The application name must have a resource table: our own name gives -6 ("Not RCT available"); the
    browser's name works, and the browser runs on undisturbed.
- **The helper:** `nac-urlpsa`, the one dynamically linked program (the PCL library can't be linked
  statically). It uses no libc of its own and links against a stub with the library's soname, so the
  build needs nothing from the firmware; on the NAC, ld.so loads the real library. The service runs it at
  start and when asked to check the bridge. How URL_PSA was found: [SELF_TELECODING.md](../research/SELF_TELECODING.md).

## Car data from the NAC's CAN

When the bridge is reachable, the web app uses the bridge's `carstate.json` (the bridge decodes AEE2001/
2004/2010 itself). When it is not, the NAC fills in from its own CAN:

- **The service decodes nothing.** It is `vuc_spy`'s one reader, keeps the CAN frames the VUC forwards,
  passes every copy on over `/tmp/nac-appserver.spy` (so nac-vucspy and the CAN tab keep working), and
  answers `GET canframes.json` with the frames as they are.
- **The web app decodes them** with the AEE2010 table in [can_table/](../../can_table/README.md), when
  `carstate.json` comes back `bridge-offline`. So a decoding fix is a web app change, never a new NAC
  binary.
- **The decode table is cross-checked against the bridge's code.** The bridge's AEE2010 `Parse()` bodies
  are the inverse of each `Generate()` (most of these frames the bridge only generated before, so the
  `Parse()` side was written for this); `can_table/bridge/` holds a copy of that code for a test that
  runs the table and the bridge's `Parse()` on random frames.
- **What the VUC forwards shapes what's possible:** most IDs come only when their data changes, plus once
  at the VUC's start ([CAN.md](../research/CAN.md)). The service starts after that burst, so values
  unchanged since boot stay unknown locally until they change; only the three periodic IDs (`0x0E6`,
  `0x0F6`, `0x120`) can be aged out. The dashboard shows a value it has never received as "Unavailable",
  and fills slow fields (odometer, fuel, trips) from the bridge's last values, shown grey.

## API relay

`?api=1` and the `/ws` monitor go through the service to the bridge, one upstream connection per client
connection. When the bridge can't be reached, the service answers `{ok:false,error:"bridge-offline"}` at
once (`/ws` is closed with 1011). A failed connect is remembered for 4 s, so a silent bridge (Wi-Fi gone)
doesn't make every call wait the 2-s connect limit. The web app judges the bridge from its own replies
and greys out the features that need it, while Dashboard (the NAC's CAN) and Multimedia (native getters)
stay live.

## Open points

- Is `vuc_canspy` a fuller CAN copy than `vuc_spy`? (It is held open by `sem_dm_server`, so reading it
  would take frames from that process; `vuc_spy` is free.)
- Which dashboard values are missing on the NAC side in a real car (a real BSI, not the bridge's
  emulation), and is the local dashboard useful enough on its own?
- Does reading URL_PSA under the browser's application name stay harmless over many reads, and on other
  NAC firmware versions?
- When should signing come back (see "No signing, for now")?

## Later

- **Telecoding through an ELM327:** a WebSocket service on the NAC alongside the ESP32 one; the web app
  flow covers scanning, first-time PIN pairing and reconnecting a known adapter
  ([Bluetooth SPP notes](../research/BLUETOOTH_SPP.md#telecoding-through-an-elm327)).
- **espflasher:** a serial upload of the web app to new firmware, for a single-step USB install (today the
  user finishes on the bridge's `/update` page after flashing).
- **More NAC pages** served by the service, using what the core bundle exposes. The first one, the
  settings page, is its own SPA rather than an extension of the core bundle ([NAC_SETTINGS_PLAN.md](NAC_SETTINGS_PLAN.md)).
- **Factory NACs without a bridge** are already covered by the service; it needs testing in such a car.
- **More room on the bridge** (an 8/16 MiB flash, or an in-firmware partition migration) if the web app
  ever outgrows littlefs.
