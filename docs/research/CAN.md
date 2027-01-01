# CAN on the NAC: where the messages arrive and who parses them

Firmware `NAC_SOC_SYS_42.01.72.32_NAC` (build `#1-200318`). Read-only over SSH (file descriptors, loaded
libraries, `/proc`, `/dev`) plus the decrypted VUC firmware; nothing was changed on the unit.

## Summary

- Linux itself is **not on the CAN bus**: no `can0`/SocketCAN, no CAN protocol in the kernel
  (`/proc/net/can` is absent, `/proc/net/protocols` has no CAN), no CAN interrupt.
- The vehicle buses are handled by a separate **vehicle microcontroller (VUC)**, which talks to the i.MX6
  over a serial line.
- The CAN data arrives on **`/dev/vuc_can`**, read by **`SensorFramework`** through its plugin
  **`/usr/lib/libCanPlugIn.so`**.

## Path from the VUC to the applications

```
CAN bus(es) ── VUC microcontroller
                 │  UART, 2 Mbit/s, 8E1  (/dev/ttymxc1)
                 │  ldattach -8e1s 2000000 19 /dev/ttymxc1   (line discipline 19)
                 ▼
          kernel driver "vuc"  (char major 246, /sys/class/vuc, also vuc_sim)
                 │  one character device per function
                 ▼
          /dev/vuc_can ──► SensorFramework ──(libCanPlugIn.so)──► other apps
```

The `vuc` kernel driver splits the multiplexed serial stream into per-function devices. Other apps
(`CarInfo`, the navigation apps) don't open `vuc_can`; they get the values from SensorFramework (over D-Bus
or shared memory: not verified).

## Reading the CAN: `/dev/vuc_spy`

The `vuc` driver (`ntw.ko`) copies **every frame to and from the VUC** into `/dev/vuc_spy` (channel 0x26)
while someone has it open, which nobody does in normal operation. It's a copy, so reading it takes nothing
away from SensorFramework (`nac-vucspy`, `nac/tools/vucspy/`, is the reader; the App service is the one
reader in normal use and passes copies on, see [WEBAPP_ROADMAP.md](../development/WEBAPP_ROADMAP.md)).

One `read()` is one copy:

```
byte 0     1 = from the VUC, 0 = to the VUC
byte 1     1 = main link (rtp)       (only 1 seen)
byte 2..3  0
byte 4..7  time, ms, little-endian   (NAC uptime)
byte 8..   the link frame:
             aa aa            sync
             seq              from the VUC 0x03, 0x04, …; the NAC's acks echo it | 0x20
             len              payload length (0 for an ack)
             payload          channel byte + the channel's message
                              (channel 02 = the vuc_can message:
                               02 03 <VUC ms, 4 BE> <ID, 2 BE> <len> <data>)
             checksum         1 byte
           cut at 150 bytes
```

Example, a CAN frame `0x0E6`:

```
01 01 00 00 48 3b 2a 00  aa aa 05 11  02 03 00 2a 3f 55 00 e6 08 00 ff ff ff ff 00 00 00  19
```

The channels seen: **02 = `vuc_can`** (the CAN frames, plus status type 7 and clock sync type 0x0a);
**07 = `vuc_tra`**, the VUC's text log (`<3>00h46m08s480~M12~ERR~[TMP] ...`). The driver drops the oldest
copy when its queue is full; whether copies are ever lost under load, and the checksum algorithm, aren't
worked out (neither is needed for reading).

So reading CAN needs no `LD_PRELOAD` tap inside SensorFramework: a `vuc_spy` reader that unwraps channel 02
is enough, with no root-fs change and no SensorFramework restart.

## What the VUC forwards

The VUC does not forward the whole bus. With a simulated BSI changing values on the bench, **26 IDs**
appeared, each new value at once:

- **Periodically:** only `0x0E6` (100 ms), `0x0F6` (~216 ms), `0x120` (1 s, multiplexed: 3 payloads in
  turn). An idle capture shows only these three, so their "period" in the monitor is really the time
  between changes for the others.
- **On change (plus once at the VUC's start):** the rest, e.g. `0x036`, `0x0B6`, `0x0E1`, `0x10B`, `0x126`,
  `0x128`, `0x161`, `0x168`, `0x1A1`, `0x221`, `0x227`, `0x228`, `0x236`, `0x260`, `0x261`, `0x276`,
  `0x2A1`, `0x2B6`, `0x2E1`, `0x336`, `0x350`, `0x3B6`, `0x3E7`.
- `0x336` / `0x3B6` / `0x2B6` carry the VIN in ASCII (3 + 6 + 8 characters).

**`0x21F` (steering-wheel radio controls) never reaches `vuc_can`:** the VUC turns it into key messages on
`vuc_key` (channel 5). A volume+ press (`0x21F = 08 7D 00`) came out as `01 0c 00/10/05/09`, the same as a
knob notch. So some CAN IDs reach Linux only as converted events on another channel.

### The catalogue (which IDs are forwarded at all)

`libCanPlugIn.so`'s `g_CanFrameInfo_Table` (0x3c0 bytes, 120 entries of `u16 id, u16 kind, u16 group, u16 0`)
lists the **100 IDs** SensorFramework can handle (all 26 seen above are in it):

- **Group 0 (27 IDs):** `0x01C 0x069 0x129 0x131 0x15B 0x165 0x169 0x19B 0x1A5 0x1A9 0x1DB 0x1E5 0x1E9
  0x21B 0x224 0x25B 0x264 0x29B 0x2DB 0x2E9 0x329 0x35A 0x364 0x385 0x39B 0x3A1 0x3A4`.
- **Group 1 (~70 IDs),** the classic PSA comfort set: `0x036 0x0A1 0x0B6 0x0E0 0x0E1 0x0E2 0x0E6 0x0E7
  0x0E8 0x0F6 0x10B 0x120 0x126 0x128 0x160 0x161 0x162 0x166 0x168 0x1A0 0x1A1 0x1A2 0x1A3 0x1D0 0x1DC
  0x1E1 0x1E2 0x1E7 0x1E8 0x217 0x220 0x221 0x227 0x228 0x236 0x25C 0x260 0x261 0x267 0x268 0x276 0x2A1
  0x2A7 0x2A8 0x2AD 0x2B6 0x2D7 0x2E0 0x2E1 0x2E7 0x31A 0x31F 0x320 0x336 0x345 0x350 0x361 0x369 0x39A
  0x3A3 0x3A9 0x3B6 0x3C5 0x3D0 0x3E0 0x3E1 0x3E7 0x3F0 0x19C`.
- **Groups 2/3** (several entries each, multi-frame/USDT): `0x229 0x00A9 0x328` / `0x2A2 0x1B6 0x305`.
  `kind` is 4, 5 or 7; what groups 0/1 mean isn't known.

`CCanPlugIn::setCanCatalogType(t)` accepts 0 or 1 and writes 3 bytes `42 0f <t>` to `/dev/vuc_can`; the VUC
answers with a type `0x0e` message. The strings `getSignalDefaultValue(AEE_2004)` / `(AEE_2010)`,
"unknown frameId for codded catalog" and "setCanCatalogType received:" show the catalogue (AEE2004 or
AEE2010) is part of the NAC's **coding**, and the VUC forwards only that catalogue's frames. The command
and the VUC's `0x0e` answer happen when SensorFramework starts, so a spy started before that catches both.

## `/dev/vuc_*` devices and their users

All are char major 246 (`vuc`); users found by matching `/proc/*/fd/*` (PIDs change between boots).

| Device | Process | Likely role |
|---|---|---|
| `/dev/vuc_can` | **SensorFramework** | vehicle CAN data |
| `/dev/vuc_canspy` | **sem_dm_server** | CAN monitoring ("spy"), for diagnostics |
| `/dev/vuc_tra` | sem_dm_server | the VUC's text log (trace) |
| `/dev/vuc_dia` | diagMgrProcess | diagnostics |
| `/dev/vuc_sys` | NodeStateManager | power / lifecycle / system state |
| `/dev/vuc_key` | UIFwkMasterProc | keys / steering-wheel buttons |
| `/dev/vuc_key2` | AudioSystemAdapter | keys (audio-related) |
| `/dev/vuc_aud` | AudioSystemAdapter | audio control |
| `/dev/vuc_rad` | RadioApp | radio tuner |
| `/dev/vuc_dab` | rtprouter | DAB |
| `/dev/vuc_swl` | MotherboardLoad | software loading / update of the VUC |

`vuc_spy` (minor 4) and `vuc_canspy` (minor 5) are distinct: `vuc_canspy` is held open by `sem_dm_server`,
so reading it would take frames from that process; `vuc_spy` is free.

## SensorFramework

- `/usr/bin/SensorFramework`: ~2-3 % CPU, 18 threads, ~11 MB resident. The **only** process with
  `/dev/vuc_can` open and the **only** one that loads `libCanPlugIn.so` (the other file mentioning
  `vuc_can` is `/usr/bin/sem_dm_server`).
- Other plugins it loads: `libgnssdPlugIn.so` (GNSS), `libgyro3dPlugIn.so` (gyro), `libUsbPlugIn.so`,
  **`libVSC.so`** (vehicle signals?), `libposgen.so`, `libsem_dm_client.so`, `libpersistence_client_library.so`
  and others. It also has `/dev/ttymxc2` open (probably the GNSS receiver). So it is a positioning /
  vehicle-data service that the other apps read from.
- `sem_dm_server` holds `vuc_canspy` and `vuc_tra` and talks to SensorFramework (`libsem_dm_client.so`): a
  diagnostic/logging tap rather than the main consumer. `CarInfo` opens no vuc device; it is a consumer of
  vehicle data, not a CAN reader.

## The VUC transmits only a fixed set of IDs (so 0x268 can't be injected)

From the decrypted VUC firmware (`VuC_1MB.s`, a Renesas V850E3v5 image) and confirmed on the bench NAC
(42.01.72.32).

**The question.** A user's Arduino turns the NAC's speed-limit frame `0x1E9` into the CVM camera's `0x268`
so the cluster and HUD show a speed-limit sign without a camera fitted. Could the NAC emit `0x268` itself?
`setSignals` can't: `libCanPlugIn` lists `0x268` among the frames the NAC **receives** (group 1), and
SensorFramework refuses to transmit it. The only lower route is a raw write to `/dev/vuc_can`
(`42 01 <id,2> 08 <8 data>`), which is what the VUC itself is handed.

**What the firmware shows.** The VUC emits a **fixed list of 31 IDs** onto the INFODIV bus, in a periodic-TX
table (ID, period ms) and a matching forwarding table:

```
0x01C 0x069 0x129 0x131 0x15B 0x165 0x169 0x19B 0x1A5 0x1A9 0x1DB 0x1E5 0x1E9 0x21B 0x224 0x25B
0x264 0x29B 0x2DB 0x2E9 0x329 0x35A 0x364 0x385 0x39B 0x3A1 0x3A4 0x3F1 0x4A4 0x524 0x5E4
```

These are the "OVIP producer" frames the SOC writes over `vuc_can` and the VUC paces onto the bus; the
NAC's guidance frames (`0x169`, `0x1E9`, `0x264`, `0x129`, `0x3A1`) are among them. **`0x268` is not** — it
appears only in a receive-side routing table (`0x268 -> 0x3B6`), i.e. the VUC treats the camera's `0x268`
as an **input**. (The NAC also transmits `0x229`/`0x328`, street name and media text, which aren't in the
table because they are multi-frame ISO-TP on a separate path; `0x268` is a plain 8-byte frame.)

**Bench result (42.01.72.32).** `tools/rawcan/` wrote raw frames to `/dev/vuc_can` and watched the bus
through the bridge's `/slcan`:

| Frame | Over the link, acked by the VUC | On the bus |
|---|---|---|
| `0x169` "turn right, 100 m" (control) | yes | yes, ~1.1 s after the send started, then ~once a second |
| `0x268` 50 km/h (`32 10 00 ..`) | yes, within 2 ms | no (watched ~12 s) |
| `0x268` no limit (`FF 10 00 ..`) | yes, within 2 ms | no (watched ~7 s) |

The frame isn't dropped silently: ~8 ms after each `0x268` ack (never after `0x169`) the VUC logs, on
`vuc_spy`:

```
<3>00h02m59s683~M07~ERR~[RTR] CAN TxUUDT (0x268) not updatable by SOC
```

So the VUC's router refuses the ID from the SOC, and the NAC can't emit `0x268` by a raw write. Not known:
whether the log line is printed for any ID outside the table or only for frames the VUC knows but keeps
from the SOC, and whether another VUC path could send it.

## Open points

- Whether `vuc_spy` ever drops copies under load, and the link checksum (not needed for reading).
- Whether the "only 3 IDs on an idle bench" is because the simulator sends one platform's IDs while the
  NAC is coded for the other catalogue; needs the simulator's ID list and the NAC's coded catalogue.
- Whether another VUC path could transmit a receive-only ID like `0x268`.

## Commands used

Run on the NAC over SSH (root, Dropbear on port 2222). The `/proc` scans are slow over the serial console.

```sh
ls /sys/class/net; ls /proc/net/can; cat /proc/net/protocols   # no CAN in Linux
ls -la /dev | grep -iE "vuc|ttymxc|spi"
grep -E "^ *(246|207|153) " /proc/devices                        # 246 = vuc
tr '\0' ' ' < /proc/$(pidof ldattach)/cmdline                     # ldattach -8e1s 2000000 19 /dev/ttymxc1

# who has which vuc device open
for p in /proc/[0-9]*; do for fd in $p/fd/*; do t=$(readlink $fd 2>/dev/null)
  case "$t" in /dev/vuc*) echo "${p#/proc/} $(cat $p/comm) -> $t";; esac; done; done | sort -u

# which binaries mention vuc_can, and who loads the CAN plugin
grep -l vuc_can /usr/lib/*.so* /usr/bin/*
grep -l libCanPlugIn /proc/[0-9]*/maps
awk '{print $6}' /proc/$(pidof SensorFramework)/maps | grep '\.so' | sort -u
```
