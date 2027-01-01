# Wireless Android Auto on the NAC

How wireless Android Auto works on a NAC that only knows Android Auto over USB, what our programs do for it, and
what was tried without success. Everything here was read from the firmware's files or seen on a NAC, unless it
says otherwise. What isn't confirmed yet is in one list at the end. Addresses are those of 42.01.72.32; the other
firmwares are in [FIRMWARE_FILES.md](FIRMWARE_FILES.md#wireless-android-auto).

**In short**

- The phone finds Android Auto's service on the NAC over Bluetooth, gets the hotspot's name and key there, joins
  the hotspot, and opens a TCP connection. Over that runs the same message stream as over USB.
- The NAC's Bluetooth library can serve one more port that nobody uses, `MIP`. A patched copy gives it Android
  Auto's UUID.
- The NAC's own hotspot is used, on 2.4 GHz. 5 GHz doesn't start on this hardware.
- `libnac-aawifi.so`, loaded into the Android Auto service, puts the phone's TCP connection where Cinemo's stack
  expects a USB device.
- The NAC has one radio. While its own Wi-Fi client uses it, sessions break off, so the client is off during a
  session (`CLIENT_OFF=1`).

## The pieces

| Piece | What |
|---|---|
| `start.d/65-aanav.sh` | puts `libnac-aawifi.so` and `AAWIFI_PORT` into the Android Auto service's drop-in in `/run` when `WIRELESS=1`, next to `libnac-aanav.so` |
| `start.d/66-aawifi.sh` | Bluetooth patch, firewall, the daemon under a restart loop; `WIRELESS=0` undoes all of it |
| `nac-aawifi daemon` | waits for the phone, switches the hotspot and the client, starts the session, does the handshake, recovers from stuck states |
| `bin/aawifi-helper.sh` | the hotspot and the Wi-Fi client, called by the daemon |
| `libnac-aawifi.so` (`src/hook.c`) | the phone's TCP connection in place of USB |
| `etc/aawifi.conf`, `etc/aawifi.key` | settings; the hotspot's key, made once |
| `etc/aawifi.phones` | the phones that used wireless Android Auto here |
| `bench/` | scripts for experiments, not in any package |

`65-aanav.sh` belongs to the app `aanav`, so an install from a USB stick needs that package too.

## A session, step by step

1. The phone connects over Bluetooth as usual and opens the RFCOMM port with Android Auto's UUID (`MIP`).
2. The daemon sees it and starts the hotspot (`ap-on`), takes the client off (`client-off`), and calls the
   Android Auto service: `com.contiautomotive.AAPService`, `/com/contiautomotive/AAPService`,
   `CEDevice.connect("usb:///dev/bus/usb/999/001", 1)`. The service starts its usual session, into the hook.
3. The daemon does the handshake on `MIP`'s pty. The phone joins the hotspot, gets an address from `wifimgr`'s
   `dnsmasq` and connects to TCP port 5288 (`PORT`).
4. Cinemo speaks first (the version request), then TLS and the session, as over a cable.
5. `IDLE` seconds after the last phone and session, the hotspot goes off and the client comes back.

A wired phone works as before with both hooks loaded. While a wireless session runs, a cable is ignored.

After installing, **remove the NAC on the phone and pair again** if it was paired before: Android keeps the list of
a device's services from the pairing, and won't look for the new one. Android Auto's own switch for wireless is
gone since 8.7; it is on by default.

## Bluetooth

**The car is the server,** the phone connects to it (as in the open-source WirelessAndroidAutoDongle). UUID
`4de17a00-52cb-11e6-bdf4-0800200c9a66`.

**The NAC's stack** is CSR Synergy (`btsvc_main_9300`), not BlueZ. It has no call to register a service.
`libbt-spp.so` activates four local ports at start: `COM1` (also used for the ELM327 link), `CEA`, `IAP` and `PSA`, each with
a pty (`Serial.Manager.GetPortPty`). The D-Bus API is in `BLUETOOTH_SPP.md`. The coding key `ERG_OIP_BT_SPP_CEA_UID` is no way in: it is a
UUID the NAC looks for on the phone, so the wrong direction.

**The patch.** The library has a special case for a port named `MIP`: it gets a fixed 55-byte SDP record, and no
port has that name. `nac-aawifi patch-spp` makes a copy in `/run` with `PSA` renamed to `MIP` and Android Auto's
UUID in the record:

```
09 0001 35 11 1c 3d92d640-ad7f-11e0-b780-0002a5d5c51b   service class: Android Auto's UUID goes here
09 0004 35 0c 35 03 19 0100  35 05 19 0003 08 00          L2CAP, RFCOMM channel (filled in)
09 0100 25 03 "MIP"                                       service name
09 0005 35 03 19 1002                                     public browse group
```

- Newer firmwares have a gate as well: their `CSR_BT_SPP_CONNECT_IND` handler rejects a port that isn't in
  `spell_selected_ports` ("SPP .. is not associated with PCB or SCB, rejecting"), and `MIP` never is. The phone
  then opens the channel, the stack drops it, and the hotspot never starts. The patch makes that branch
  unconditional. The stock ports are in the list, so nothing changes for them.
- The offsets are in [FIRMWARE_FILES.md](FIRMWARE_FILES.md#wireless-android-auto), the SHA-256 sums before and
  after in `spp_libs` in `aawifi.c`.
- `66-aawifi.sh` bind-mounts the copy over `/usr/lib/libbt-spp.so.1.0` and restarts `bluetooth.service`. To
  unmount it, Bluetooth has to stop first ("target is busy"). If Bluetooth doesn't come back with `MIP`, the
  script undoes the patch.

**The handshake.** Each message: 2 bytes payload length, 2 bytes ID (both big-endian), then protobuf.

| ID | Message | From | Contents |
|---|---|---|---|
| 1 | `WifiStartRequest` | car | 1 IP address, 2 port |
| 2 | `WifiInfoRequest` | phone | empty |
| 3 | `WifiInfoResponse` | car | 1 SSID, 2 key, 3 BSSID, 4 security mode (8 WPA2 personal), 5 access point type (1 dynamic) |
| 6 | `WifiConnectStatus` | phone | 1 status, 0 good |
| 7 | `WifiStartResponse` | phone | 3 status, 0 good |

The phone connects to TCP about 10 s after the start of the handshake.

**Restarting `AndroidAutoApp` leaves Bluetooth stuck** until `bluetooth.service` is restarted: the connection
manager loops (link up, SDP search, link down with reason 16, every ~6 s), the phone shows "Connecting" and never
opens `MIP`. Anything that restarts that app has to restart Bluetooth after it.

## Cinemo over TCP

`libNmeAndroidAuto.so` (v1.5) has only a USB transport. It reaches USB through two functions it imports from
`libNmeBaseClasses.so`:

- `NmeClassFactory::CreateUSBLib`: the USB library object, kept at transport `+0x4c`.
- `NmeUSBLibAOAP::LaunchAOA(lib, path, accessory info, callbacks, int, int, NmeString &path out, IfaceInfo &,
  NmeUSBAutoDeviceHandle &)`. `IfaceInfo` is 10 bytes: byte 1 the interface, byte 2 the IN endpoint, byte 6 the OUT
  endpoint. `NmeUSBAutoDeviceHandle` is `{lib, handle}`; its destructor calls the library's slot `0x3c`.

The USB library's table of functions:

| Slot | What |
|---|---|
| `0x38` / `0x3c` | open(path) / close |
| `0x44` | called on stop, probably cancel |
| `0x5c` / `0x60` | get / set configuration |
| `0x64` / `0x68` | claim / release interface |
| `0x70` | bulk transfer (lib, handle, endpoint, buffer, length, int *done, timeout ms): the writes |
| `0x74` | the same with timeout -1: the reader thread |
| `0x84` | detach kernel driver |

Results: 0 done, -7 timeout, other negatives errors.

**The hook** listens on `AAWIFI_PORT` inside the service and keeps the newest connection. For a path with
`/dev/bus/usb/999/`, its `LaunchAOA` waits up to 20 s for that connection and returns interface 0, endpoints
`0x81`/`0x01` and a marker handle. Slots `0x3c`-`0xa0` are wrapped: with the marker, `0x70` and `0x74` use the
socket and the rest answers "done". Real handles and other paths go to the original functions.

- It loads only in the service itself (`/proc/self/comm`): the service's children inherit `LD_PRELOAD`.
- **A waiting connection is checked before use** (`MSG_PEEK`). A phone sends nothing first, so a connection that
  reads 0 is a closed one from an earlier try. Without the check every try took the connection of the one before,
  and no session ever started.
- **TCP keepalive** (idle 2 s, interval 1 s, 3 probes, `TCP_USER_TIMEOUT` 6 s): a phone that leaves the Wi-Fi
  usually sends no FIN. Without keepalive the reader waits for ever, Android Auto stays frozen on its last frame,
  and the hotspot stays on. With it the session ends in about 5 s. A quiet but live phone answers the probes.
- `/tmp/nac-aawifi.session` is `1` while a wireless session runs; the daemon reads it.

## The hotspot

`com.contiautomotive.WIFI.MgrService`, `/com/contiautomotive/WIFI/WIFIObject`, `com.contiautomotive.WIFIManager`:
`ApEnable`, `ApDisable`, `GetApStatus` (30 on, 31 off), `ApReadConfig`, `ApWriteConfig`, `ApListSta`.
`wifimgr` then runs `hostapd -n` and `dnsmasq` on `unifi1`: 172.31.254.1/24, DHCP .2-.30. `hostapd` alone does
nothing: `wifimgr` switches the chip to access point mode.

- **The NAC's own hotspot settings stay.** `ap-on` bind-mounts a copy of
  `/Data/mnt-wt/public/efs/wifi/shim-hostapd.conf` with our SSID, key, channel and width; `ap-off` unmounts it.
- **Is it on?** `GetApStatus` can say 30 without a hotspot, and the address stays after `ApDisable`. Only
  `iwconfig unifi1` with `Mode:Master` *and* an address count.
- **Firewall on `unifi1`:** TCP 5288 and DHCP. This iptables has no working `-C`, so each rule is deleted before
  it is added.

**Channel and width.** `CHANNEL` (`auto`, 1, 6, 11) and `WIDTH` (40 or 20 MHz) are there to try against stutter.
The defaults keep the NAC's own `channel=0` (automatic) and `ht_capab`.

- 40 MHz needs its second half inside the band: `[HT40+]` on channel 1, `[HT40-]` on 11. 20 MHz takes both out.
- A change counts from the hotspot's next start. If the first try fails, the second goes without these settings.
  The event log's `ap-on` line has the frequency it got.
- Bluetooth hops over the whole band, so a channel only avoids other Wi-Fi networks; 20 MHz leaves Bluetooth more
  room. To compare, count the music's underruns (`snd_pcm_avail() -> -E_PIPE`) per minute: about 23 in a car with
  the automatic channel.

### 2.4 GHz also caps the picture at 720p

The phone refuses 1080p on a 2.4 GHz link itself, whatever the NAC offers:

```
GH.CAR.VIDEO: VideoCodecResolutionType 3 (3) is not allowed due wireless frequency.
```

The same phone took 1080p through a wireless dongle on 5 GHz, with the same offer from the NAC. So over our hotspot
full screen shows a 720p picture scaled up (`AA_FULLSCREEN.md`). To see the phone's side: `adb logcat -v
threadtime` during the session, then look for `GH.CAR.VIDEO`, `FREQUENCY_USED` and `DisplayParams`.

### 5 GHz doesn't start

With `hw_mode=a` on channel 36 or 44, 20 or 40 MHz, with or without 802.11n, country HU or EU, and with the client
off, `unifi1` tunes to the channel but stays "Managed", and `wifimgr` logs `NME startApCfm s=4`.

> **A failed 5 GHz start leaves the Wi-Fi stuck** ("WiFi AP already enabled", `iwconfig` hanging, the client not
> reconnecting). Only a reboot helped. Stop after the first failure.

- **The likely reason is the board's Wi-Fi profile.** Setting `0x80e4` (`CsrWifiSmePsidBandSupportedBitmap`) in
  `/lib/firmware/subsys2_config2.hcf` is 1: 2.4 GHz only (2 is 5 GHz, 3 both). The bench unit is a Wave 3 and its
  file is the firmware's `wave2` profile; `gwm` and `sgm` have 1 too. The driver lists channels 36-48 all the same.
  Which check in the SME returns the 4 (`unifi_helper`, `0xad63c`) isn't known.
- The chip family (CSR 9300) can do 5 GHz, but the
  [filing of the NAC EUR Wave3](https://fccid.io/ZFW-NACEUR3) lists only 2412-2462 MHz, so the board's antenna and
  calibration for it are unknown. Changing the profile is risky and touches radio rules; not tried.
- `hw_mode` does reach the helper (`CsrWifiShimApStartConfig`, `0x1857c0`), so the config isn't the problem. The
  module parameter `use_5g` isn't used by anything we found.
- More logs would need `unifi_helper --log-level-text CsrWifiSme..A`, but `wifimgr` starts it with fixed options.
- **As a client** the NAC doesn't see 5 GHz networks either, so an external 5 GHz access point is no way around it.
  A USB Ethernet adapter might be (the firmware has `asix.ko` and `ax88179_178a.ko`); not tried.

## The NAC's own Wi-Fi client

Client (`unifi0`) and hotspot (`unifi1`) share one radio, also on different channels. The client scans nearly all
the time; the phone then goes quiet for seconds, and Cinemo ends the session (`No PingResponse within time
received`, `onEndSession reason: 102` or 104).

| Client | Sessions with the same phone, same place |
|---|---|
| connected (`CLIENT_OFF=0`) | 41, 21, 11 and 44 s |
| off (`CLIENT_OFF=1`) | 3 min 45 s, until Android Auto was switched off on the phone |

With `CLIENT_OFF=1` SSH is gone during a session: use the UART. To read the system log then, run `dlt-receive` on
the NAC itself.

**Keeping it off.** A connman `Disconnect` alone doesn't hold: connman reconnects, or joins another saved network
it finds later.

- `client-off` takes `AutoConnect` from every saved network in range. `client-keep-off` does the same every 5 s
  for those found later, and disconnects one that was already joined. connman can't change a network it doesn't
  list at that moment (`UnknownObject`).
- connman keeps `AutoConnect` across a reboot, so the changed networks are in
  `/Data/mnt-wt/custom/var/aawifi-client.off`. A network leaves that list only when its `AutoConnect` reads back as
  on. `client-on`, `client-restore` (after a reboot) and `client-check` all try.
- `client-on` connects only the network the client was on before.

**Getting back on a lost network** (`client-check`, `RESCUE=1`): every 5 minutes while nothing runs, not in the
first 3 minutes after a start.

- The first check that finds the client off only notes it; the next one connects the best saved network in range.
  So it takes 5 to 10 minutes. This leaves time to change the network on the NAC's screen.
- A client that is connecting is never interrupted.
- After 2 failed connects in a row the Wi-Fi chip is reset.
- It also switches `AutoConnect` back on for the network it had to connect, so with `RESCUE=1` it doesn't stay off
  when someone switched it off on purpose.
- With `WIRELESS=0` it still runs, as `nac-aawifi client-watch`: the chip can fail by itself (`CCP_EVENT_LEVEL_FAULT`
  in the kernel log, then `Join failed, status -110`). `RESCUE=0` switches it off.

## Recovering by itself

| What goes wrong | What the daemon does |
|---|---|
| **Bluetooth stuck:** a phone that used wireless before is connected but doesn't open `MIP`, or keeps trying to connect | after `STUCK` s restarts `bluetooth.service`, once until `MIP` opens or no phone is around for 5 minutes (`RESCUE=1`) |
| **The hotspot doesn't start** (`BSS-START FAIL`, `'BSS-START' command timed out`); a later try can work with nothing changed | `ap-on` tries twice; then the daemon resets the Wi-Fi chip and tries again (`RESCUE=1`) |
| **The hotspot went away** (`wifi.service` restarted, or the NAC's own hotspot switch) | checks `unifi1` every 5 s and when `MIP` opens; cleans up (`ap-lost`) and starts it at the phone's next try |
| **The Android Auto service refuses sessions:** `CEDevice.connect` answers 6 though none runs, after one that ended badly | restarts `oip-pi-androidauto.service` and connects again. That session has no night mode, speed or GPS (see the list at the end) |
| **The daemon is restarted** while the hotspot is on, as after a change of settings | leaves the hotspot and the client as they are; the next daemon takes over from `/run/nac-aawifi/handover`, and the session goes on |

- **The chip reset** is a restart of `wifi.service`. It takes the client off for about 8 s, and is done at most
  every 10 minutes.
- **Neither restart** (Bluetooth, Wi-Fi chip) is done during a call, while it rings, or while any Android Auto
  session runs. Asked with `TelephonyService` (`GetCalls`, `GetRingState`, `GetDeviceConnection`: 2 connected; phone
  `com.contiautomotive.PhonePlugin_BT`) and `CEDevice.getConnectionState` (1 connecting, 2 connected, 4 none).

## The event log

`/Data/mnt-wt/custom/var/aawifi-events.log` (at 64 KB it moves to `.1`) survives a reboot; `/tmp` doesn't, and the
journal keeps about 2 minutes. It has the daemon's decisions, each handshake's outcome, every hotspot try, and
`wifimgr`'s own lines after a failed one. `aawifi-helper.sh event TEXT` adds a line. Without SSH commands: the
manager's task **Wireless Android Auto: event log**. The daemon's full log and the hook's (`/tmp/nac-aawifi-hook.log`)
are in `/tmp`.

## Starting by hand: what stands in the way

Wireless starts by itself whenever a known phone is near. Waiting for a tap on the NAC's Android Auto icon, as a cable does the
first time, was tried and dropped. In `libAndroidAutoAppLogic.so` (`AndroidAutoApp`):

- **The icon** is lit only while a USB device is attached (`CAAPCEDeviceConnectionManager::sltDeviceAdded`,
  `CAAPCEDeviceFrontend::sltUSBAttached`). Queuing that slot on the app's main thread does light it. A tap calls the
  frontend's `connect` (vtable slot 14).
- **The screen switches by itself** in four ways: the phone's Bluetooth pairing request
  (`initiateBTPairingAndSetVideoFocusProjected`), the phone's video being ready (`sltNewVideoProperties`), its
  request for the screen (`sltNewVideoFocusReq`), and the HMI's own "Android Auto connecting..." page once
  connected. Holding back the first ends the session after ~30 s; holding back the first three leaves the last.
- **The phone doesn't wait.** Without a handshake it closes `MIP` after ~15 s. With the handshake done and no data
  on TCP it gives up after ~12 s.

**Idea, not started:** let the daemon hold back the handshake. The phone then stays an ordinary Bluetooth phone and
opens `MIP` again about once a minute, so a start takes up to a minute. It could have the modes automatic, manual, and "if used on the
last drive", with a swipe or a button on the NAC page as the trigger. A stop would have to refuse
the handshake too, or the phone comes back at once.

## Not confirmed yet

- After the daemon restarted the Android Auto service, the session has no night mode, speed or GPS from the car,
  because `AndroidAutoApp` isn't restarted with it (`ANDROID_AUTO.md`, "The sensor pipe"). Restarting that too needs
  a Bluetooth restart in the middle of the phone's connect.
- Whether a fixed channel or 20 MHz helps against the stutter on 2.4 GHz.
- Two sessions in a car (10 and 15 s) ended without the client on any network.
- The hotspot took 31-42 s to start while the client was scanning. The phone had given up by then and needed a
  second try.
