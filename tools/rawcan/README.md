# nac-rawcan: can the NAC put 0x268 on the CAN bus?

A bench test for the idea of replacing an Arduino that translates the NAC's
speed-limit frame `0x1E9` into the CVM camera's `0x268`, so the MATT_C and
HUD show a speed-limit sign without a real camera. See
[docs/research/CAN.md](../../docs/research/CAN.md), "The VUC transmits only a
fixed set of IDs".

`setSignals` won't transmit `0x268` (SensorFramework lists it as a received
frame). The only lower route is a raw write to `/dev/vuc_can`, which the VUC
may or may not forward to the bus. The decrypted VUC firmware's transmit table
does **not** list `0x268`, and the bench test confirmed it: the VUC refuses the
frame (see Status).

## Files

- `rawcan.c` -- a small static ARM program. Writes one raw frame
  (`42 01 <id,2> 08 <8 data>`) to `/dev/vuc_can`, accepts only `0x169` and
  `0x268`, and after the write watches the VUC link copies (`vuc_spy` or
  nac-appserver's `/tmp/nac-appserver.spy`) to log whether the frame reached
  the VUC and was acknowledged. It cannot see the bus itself.

  ```
  nac-rawcan [-n] [-d device] [-S socket] [-s spy] [-l log] [-w seconds] ID BYTE x 8   (hex)
  nac-rawcan 268 32 10 00 00 00 00 00 00
  ```

- `run_test.py` -- runs the whole test from the PC. Copies `nac-rawcan` to the
  NAC, watches the bus through the bridge's `/slcan` (listen-only), then:
  1. 10 s baseline (stops if `0x169` is missing or `0x268` is already there);
  2. sends `0x169` "turn right, 100 m" as a control, then restores it;
  3. sends `0x268` at 50 km/h, then "no limit" (`FF`).

  ```
  python tools/rawcan/run_test.py PATH_TO_nac-rawcan [--nac IP] [--bridge IP]
  ```

  It writes `rawcan-<time>.log` and prints the result: whether `0x268`
  reached the bus and whether the control did. If a MATT is connected, watch
  whether it shows the right arrow and then the 50 sign.

## Building

Not in the Makefile (a one-off bench test). Build it like the other NAC
programs, static for the i.MX6:

```
arm-linux-gnueabihf-gcc -O2 -std=gnu99 -Wall -Wextra -Werror \
    -march=armv7-a -mfpu=vfpv3-d16 -mfloat-abi=hard -static \
    -o nac-rawcan tools/rawcan/rawcan.c && arm-linux-gnueabihf-strip nac-rawcan
```

## Status

**Run on the bench NAC (42.01.72.32) on 2026-12-29: `0x268` does not reach the
bus.** The control `0x169` did. Both `0x268` frames went over the link and were
acknowledged, and each time the VUC then logged:

```
[RTR] CAN TxUUDT (0x268) not updatable by SOC
```

Whether a connected MATT_C / HUD showed the control arrow wasn't recorded.
Details: [docs/research/CAN.md](../../docs/research/CAN.md), "The VUC transmits
only a fixed set of IDs".

The emulator's VUC accepts any ID, so it can't be used to repeat this test.
