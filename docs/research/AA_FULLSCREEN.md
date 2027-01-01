# Android Auto across the full 1920x720 screen (research notes)

Stock, Android Auto shows in a 1200x720 window in the middle of the 1920x720 screen (x 360-1560), between
the two 320-px side columns that `HMIInternalApplication` draws ([HMI_SLOTS.md](HMI_SLOTS.md)). Our
`libnac-aafs.so` makes it fill the screen, and moves the side columns out of the way. Switched on through
Tasks → Android Auto full screen or the NAC settings page; nothing on the root filesystem changes while it
is off.

Tried on 42.01.72.32. The 42.03 and 44 firmwares are worked out from the files (below); ❌ on the 44s in
the README is full screen specifically, which isn't ported there yet.

Starting point: github.com/Steprant/peugeot-nac-android-auto-fullscreen (44.07.33.32, emulator only),
whose addresses are for 44.07; everything here was looked up again in `42.01.72.32_NAC-r0_extracted`.

## What limits the width

| Where | What | 42.01.72.32 |
|---|---|---|
| `usr/share/ovip/ScreenManager/ScreenAreas.ini` `[WHD]` | every app area | `@Rect(320 0 1280 720)` |
| `libAAutoHMILib.so.1.0.0` `AAutoHMIUIFwkAdaptor::getVisibleArea` (`0x2ef49a14`) | caps the AA area and centres it | caps at **1200** (`cmp r3,#0x4b0` at `0x2ef49a98`; 44.07 caps at 1280) |
| `libAndroidAutoAppLogic.so` video configuration | the margins the phone is told | `720p widthMargin 80 heightMargin 0 DPI 240`, second config `480p` margin 0 |
| `conn_AndroidAutoProjection.out` `CGraphic::onSetVideoParams` | crop of the decoded frame | knows only 480p/720p, as in 44.07 |
| `HMIInternalApplication` QML `qml/StatusBar/{L,R}WHDScreenUILogicZ5.qml` | the side columns | same files as 44.07 |

The screen is `m_eEcranType 10` ("EcranPrincipale 10,25 inch HD", `m_thd = 1920`). The AA libraries are
loaded by `AndroidAutoApp` (`ovip-sys-connsrv-androidauto.service`); the side columns by
`HMIInternalApplication`; the crop by the AA service `conn_AndroidAutoProjection.out`
(`oip-pi-androidauto.service`). Neither the app nor that service may be restarted on its own
([ANDROID_AUTO.md](ANDROID_AUTO.md), "The sensor pipe"; [AA_WIRELESS.md](AA_WIRELESS.md)); the service
already carries `libnac-aanav.so`.

## Reaching full screen: the config

`libAndroidAutoAppLogic.so`'s `CAAPReadConfig` reads `/home/root/cfg` (`key=value` lines) when
`CAAPVideoScreenSize` is built, i.e. at `AndroidAutoApp` start. With the 1080p config below, plus the
getVisibleArea patch, **Android Auto fills the whole 1920x720 screen**:

```
readFromFile=true
screenWidth=1920
screenHeight=1080
widthMargin=0
heigthMargin=360
videoDPI=240
videoResolution=1080p
```

`/` is read-only UBIFS, so the file comes in as a bind mount: `/home/root` is copied to `/run/nac-aafs/home`
with `cfg` added and mounted over the original before `AndroidAutoApp` starts. The surface becomes
1920x1080 at `y = -178` (`AAutoHMIUIFwkAdaptor::sltScreenSize`), the offset being `-hm/2 + 2`
(`subgt ..., #2` at `0x2ef4df0c`/`0x2ef4df34`), so the picture sits 2 px low. The surface offset does the
cropping, so on 42.01.72.32 **no patch in `conn_AndroidAutoProjection.out` is needed for a 1080p phone**.

Lower configs were dead ends: a 720p config (`heigthMargin 240`) draws the widescreen layout but the
1280-wide surface can't fill 1920, leaving the picture at x 360 and a black strip; only a 1920-wide
(1080p) frame fills the screen. A wireless phone, though, takes 720p (it refuses 1080p on 2.4 GHz:
[AA_WIRELESS.md](AA_WIRELESS.md)), so the fallback configs and the service's crop/touch patches below are
needed too.

## The four patches in `libnac-aafs.so`

The library is preloaded into `AndroidAutoApp` (the first two patches) and into the AA service (the last
two). `libAAutoHMILib.so.1` is one of the app's `DT_NEEDED` libraries, so it is mapped when the
constructor runs, before `main()`; the constructor finds each symbol with `dlsym` (no fixed address) and
writes the patch only if the words it expects are 42.01.72.32's. Each start logs one line
(`pid=<pid> patched|already|mismatch|nosymbol|mprotect <address>`) to `/tmp/nac-aafs.log`, and the crop/
touch patches to `/tmp/nac-aafs-crop.log` (`crop=... touch=...`).

**Don't patch the running process** through `/proc/<pid>/mem`: a test write of the crop crashed the
service (signal 11) when the phone connected, a thread running half-old, half-new code. The library also
takes itself out of `LD_PRELOAD` after patching, so the `AAPMediaPlugin` children AndroidAutoApp starts
per session don't each load it (they logged `nosymbol`).

### 1. Visible area (in `AndroidAutoApp`)

`AAutoHMIUIFwkAdaptor` keeps the area in fields `+0x24` x, `+0x28` y, `+0x2c` w, `+0x30` h, read once and
kept. Seven words of the clamp-and-centre code at `0x2ef49ab4` become
`mov r3,#0x780; mov r2,#0; str r3,[r4,#0x2c]; str r2,[r4,#0x24]; nop x3` (x=0, width=1920, y/height
unchanged). Stock words: `9a000005 e2437e4b e3a0ce4b e1a0300c e584c02c e08220a7 e5842024`.

### 2. The 720p/480p fallback margins (in `AndroidAutoApp`)

The app offers the phone a list built by `getListOfAllPossibleVideoConfigurations()`
(`0x2ee57d80`): the configured 1080p, then a 720p and a 480p that copy the 1080p margins (`360`). With 360
rows of margin in a 720-row frame a 720p phone drew a squashed, letterboxed picture. Three words of the
1080p branch store the right margin per fallback, from registers already holding the numbers
(`r3 = 0xf0`, `r2 = 0xa0`):

| at | stock | patched |
|---|---|---|
| `+0xec` | `mov r4, #0` | `str r3, [sp, #0xc]` (720p: margin 240) |
| `+0xfc` | `str r4, [sp, #0x20]` (additional depth 0) | `nop` (inherits 0) |
| `+0x118` | `str r4, [sp, #0x20]` | `str r2, [sp, #0xc]` (480p: margin 160) |

(`CE_CONF_VideoProperties`: `+0` resolution, `+4` width margin, `+8` height margin, `+0x10` DPI,
`+0x14` frame rate, `+0x18` real DPI, `+0x1c` additional depth; the entry is built at `sp+4`.) The list is
then `1080p/360`, `720p/240`, `480p/160`. The surface stays 1920x1080 at `y = -178`, so the AA service
still scales a 720p picture up and the touches down (patches 3 and 4).

### 3. The crop (in the AA service)

The AA service, `/usr/bin/conn_AndroidAutoProjection.out` (stripped, not PIE, SHA-256 `50a5b763…d8`),
assumes its surface is as big as the frame. `CGraphic::onSetVideoParams` (`0x762c4`) crops a 720p frame
and places it at the same coordinates. Eight words of its 720p branch (`cmp r1, #2` at `+0xb4`) become six
`mov`s and one `stm` writing source `0,120,1280,600` and target `0,180,1920,900`: the picture x1.5 on the
visible rows.

### 4. The touches (in the AA service)

`CInputHandler::sendTouchEvent` (`0x78638`) sends a finger's surface position minus half the margins,
scaling only an 800x480 frame on a 1280x720 surface (`CorrectionFactor 1.5`); else 1:1. The phone reads
touches in pixels of its picture, so a 720p phone (told a 1920x1080 touchscreen) ignored most taps.
Thirteen words from `+0x98` compute, for a 1280-wide frame:

```
k = 0xaaab / 65536 (2/3) for a 1280-wide frame, else 1
x = x_surface * k        y = (y_surface - 180) * k
```

(180 = the 1080p margin 360 / 2 in surface pixels.) A 480p phone is not scaled yet; none chose it.

The service is (re)started only once `AndroidAutoApp` has the 1080p setup, so it sees `SFC: 1920 x 1080`;
started before that it reads touches in a 1280x720 surface and taps land up and left. A ×1.5 wrapper of the
service's `wl_touch` listener in `libnac-aanav.so` was tried and removed: it was right only for the stale
1280x720 surface.

## 42.03.31.32 and 42.03.33.42, and the 44 firmwares (from the files)

42.03.33.42 has other files but the same code at the same addresses as 42.03.31.32, so one table set
covers both; `aafs.c` keeps one set per firmware and uses the one whose visible-area words fit, and
`64-aafs.sh` knows both `libAAutoHMILib` hashes. **Not tried on a NAC.**

- **getVisibleArea** (symbol `0x2fc5bf30` in 42.03.31.32) is ~3 KB with logging around the old logic; the
  cap is **1280** (`cmp r4,#0x500` at +0x6e8, as 44.07), `this` is `sb`, `r8`/`r4` carry x/width. 7 words
  at +0x6fc become `mov r4,#0x780; mov r8,#0; str r4,[sb,#0x2c]; str r8,[sb,#0x24]; nop x3`. The same words
  fit all five 44 firmwares.
- **Fallbacks:** the entry is built at `sp+0xc` (height margin `[sp,#0x14]`), and each fallback's real DPI
  is computed by a call taking the margin in `r2`; six words make the 1080p branch's 720p/480p margins 240
  and 160, in the entry and in `r2`.
- **Crop** (`CGraphic::onSetVideoParams`, `0x76f98`): the 720p branch stores the rectangles in three
  copies at `[sp,#0x3a4..0x3b8]` (+0x10 vs 42.01); each becomes the same 8 words (6 `mov`, `add sl,sp,#0x3a4`,
  `stm`): source right/bottom 1280/600, target 0,180,1920,900.
- **Touches:** `sendTouchEvent` (`0x790d8`) calls an x helper (`0x78f9c`) and a y helper (`0x79044`), also
  used by three other callers, scaling only 800x480 (through `CorrectionFactor` `0x78ecc`). Both helpers
  are replaced whole with 42.01's formula, so every caller gets it.

The logs use `VERSION_ID` from `/etc/os-release` to tell the two 42.03 builds apart.

## The option: `FULLSCREEN` in `etc/aafs.conf`

Switched on, it is applied at every boot; switched off, everything is undone and the NAC is back to its
factory window. All of it lives in `/run` and memory.

- `bin/libnac-aafs.so` (`aafs/aafs.c`): preloaded into `AndroidAutoApp` through
  `/run/systemd/system/ovip-sys-connsrv-androidauto.service.d/50-aafs.conf`.
- `start.d/64-aafs.sh`: since `start.sh` runs after the app is up, switching on means — check the SHA-256
  of `libAAutoHMILib.so.1.0.0`; copy `/home/root` with the cfg and bind-mount it; write the drop-in;
  restart `AndroidAutoApp`, then `bluetooth.service` (stuck otherwise), then `oip-pi-androidauto.service`
  (touches right). The app must then stay up patched for 20 s, or all of it is undone and the library's
  SHA-256 is written to `etc/aafs.failed` (the manager's apply deletes it to retry). Switching off: drop-in
  out, `umount -l /home/root`, the same three restarts, only if anything was on.
- `64-aafs.sh`, `65-aanav.sh` and `66-aawifi.sh` restart the same services and `start.sh` starts them at
  once, so each takes `/run/nac-aa.lock` (`flock`, up to 300 s) first; with `FULLSCREEN=1`, 65 and 66 let
  64 go first (`/run/nac-aafs.turn`, waited up to 10 s).

### The early start

Those restarts are the fallback. Once a normal run of 64 (or 65) has seen its hook work, it writes
`custom/var/aafs.armed` (library, firmware) and installs, on the root filesystem, `nac-aafs.service` in
`oip-cpi-mandatory.target.wants` (runs the script `--early` at about 3 s) and a drop-in
`50-nac-aafs.service.conf` with `EnvironmentFile=-/run/nac-aafs.env` (read at each service start, so no
`daemon-reload`). `--early` mounts the cfg, writes the `/run` drop-in and env file, and restarts nothing;
the normal run at ~43 s then finds everything as asked and restarts nothing. It does nothing unless
"armed" fits the files, after 3 unconfirmed starts in a row, or while Android Auto already runs.
`--unhook` deletes the step; removing the app by USB leaves the unit, which does nothing without its script.
`65-aanav.sh` has the same mechanism (`aanav.armed`, `nac-aanav.service`); the wireless Bluetooth patch
(66) has no early step.

Two traps:

- **The interface must not wait for the step.** The CPU is busy at 4 s, so the step takes about 4 s;
  ordered before the columns' process, it once delayed the whole interface by over 30 s.
- **systemd's time limit is no safety net.** This NAC's systemd makes a crash dump ("Aborting with
  crashDump") and waits 30 s for it, which held Android Auto up. So the script stops itself after 12 s
  (`EARLY_MAX`).

**Not checked:** a wireless dongle with the early start, taps by hand after one, opening Android Auto
during the fallback's restarts, and a library that crashes the app at an early start (the NAC's `recovery@`
would act before the normal run).

## The side columns

The columns are plain QML on the read-only datastore, not in the library:
`/media/datastore/ui/HMIApplications/UIFramework/UIFwkApplications/HMIInternalApplication/qml/StatusBar/`,
drawn by `HMIInternalApplication` (`ovip-sys-hmi-uifwkappprocess.service`). This car uses
`LWHDScreenUILogicZ5.qml` and `RWHDScreenUILogicZ5.qml` (the `_DS` ones are the DS universe).

"Android Auto is in front" means `StatusLineApi.statusBarState` is `"SMALL"` and
`StatusLineApi.isTimeGroupVisible` false (`"NORMAL"`/true elsewhere), ~0.4 s before `screenManager`'s focus
signals. Probably the same for CarPlay (the status line knows "offboard" devices): not tested.

With `FULLSCREEN=1`, `64-aafs.sh` checks both files' SHA-256, writes copies to `/run/nac-aafs/qml/` with
more lines after `width: 320` in the root item (`COL_INSERT` in both, then `COL_LEFT` or `COL_RIGHT`). The
part that hides them:

```qml
property bool aafsHide: aafsSmall && !aafsMenu   // statusBarState "SMALL", main menu not open
y: aafsHide ? ScreenInfo.height : 0
opacity: aafsHide ? 0 : 1
```

The copies are bind-mounted over the originals and the columns' process restarted (it reads the QML at
start); it must stay up 10 s, or only the columns are undone. Moving them below the screen (not resizing:
0 px takes all input, 1 px spins the process at ~375 % CPU) takes their touch zones along, so the edges
belong to Android Auto. Notifications, settings and A/C: leaving Android Auto brings the columns back.
(Until a 2026 change this had its own switch `HIDE_COLUMNS`; full screen without it makes no sense, so it
went, and the key is ignored in older files.)

The columns' process also has its own early step: when a confirmed run keeps the files in
`custom/var/aafs-columns/` (with `armed` and `made`, a checksum of the added lines and both files), it
installs `nac-aafs-columns.service` with no `Before=`, running `share/aafs/columns-early.sh` at ~3.2 s,
which only copies the files to `/run`, mounts them, and notes the time in `/run/nac-aafs/columns.at`. The
normal run compares that with the process's start (`/proc/<pid>/stat`): in time, nothing restarts; too
late, or files from an older script, it restarts the process once. After 3 unconfirmed starts, or on
another firmware, the step does nothing. **Not checked:** Android Auto in front with the early files, and
QML that crashes the process at an early start.

### The main menu over Android Auto

The main menu opened from AA keeps the state `"SMALL"`, so the columns stayed hidden there (no clock,
notifications or settings button). They are told apart by `screenManager.sgnFocusLost` / `sgnFocusGained`
in the columns' process: `LOST` when the menu opens (from AA or another screen), `GAINED` when it closes
(also by itself after ~7 s); the volume bar, climate, settings and Applications screens fire no `LOST`. So
`aafsMenu` follows these two, and the columns come back under the menu; the NAC hides its clock while
`SMALL`, so `COL_RIGHT` shows it there. **Not tried:** whether the reverse camera, a call or a warning
pop-up over AA fires `LOST` (the columns would then show at its sides).

## The outside temperature over Android Auto

An app of its own, `nac/apps/aatemp`: a dark box with white text and a light outline (readable on AA's
light and dark maps). One switch and one position (`etc/aatemp.conf`) for every NAC, drawn in two places
because the windows differ.

**1920x720 with full screen: the left column.** Its window can be anywhere, AA's ends at x 1600.
`COL_LEFT` in `64-aafs.sh` makes `share/aatemp/column.qml` into an item of the column (`Qt.createQmlObject`)
and shrinks the column to it while AA is in front; it reads the file when AA comes to the front and every
5 s there, so changing it restarts nothing. Default place 1670, 36 (left of AA's media-card page dots).
Without full screen the column shows the temperature itself and `67-aatemp.sh` does nothing.

- The values come from the stock group (`groupTemperature.item.children`: 1 the number, 2 the ice warning,
  3 the unit; `SETTINGS_0002_Group_OutsideTemperatureLogic` in `libInternalApplicationGroupPlugin.so`), so
  °C/°F and the snowflake are the NAC's own. The number is hidden when the car sends no temperature
  (`0x0F6` bytes 5 and 6 `FF`), and then the box is too.

**800x480: AA's own window.** No side columns, and the top bar is behind AA. `67-aatemp.sh` mounts a copy
of `AAuto/qml/AAutoHMILib/INTERNET_0033SkinLogic.qml` with the box added (checking its structure, not its
hash). `AndroidAutoApp` loads the file once, when AA is first opened after its start, so switched on later
the box can need a restart.

- **The values are the NAC's own,** from a System V shared memory (`SettingsSharedMemory` in
  `libHmiCommon.so`, 1420 bytes, the only one of that size in `/proc/sysvipc/shm`): ice warning byte
  `0x546`, unit the word at `0x564` (0 °C, 1 °F: `TemperatureGroup::isFahrenheitUnit`), temperature the
  word at `0x56c` in tenths. The script reads them every 10 s through `/proc/<AndroidAutoApp>/mem`, never
  writing.
- **Checked against the car's:** byte 6 (filtered; else 5) of `0x0F6`, value / 2 - 40, from the App service
  (`canframes.json`). When they disagree by more than 4 degrees (another layout on another firmware), the
  box shows the car's in °C with the snowflake up to 3 °C (an assumption), and `67-aatemp-feed.log` has the
  bytes. The layout was read on 42.01.72.32 only.
- Default place: AA's bottom bar, between the microphone (ends ~x 125) and the media card (from ~242); -17
  with the snowflake is 100 px wide from x 136, without it from 150.

Tried on 42.01.72.32 (1920x720) and 44.07.05.22 (800x480). **Not tried:** taps on the box, other firmwares.
`/dev/fb0` screenshots sometimes show a gap through the box that the screen itself doesn't. To test:
`dbus-send --system --print-reply --dest=com.ovip.interHMI.Communication.AAutoHMI
/com/ovip/interHMI/Communication/AAutoHMI com.ovip.interHMI.Communication.AAutoHMI.sltShowAAutoMainScreen`
brings AA to the front (nothing without `--print-reply`), and key `24` opens the main menu
([VUC_SIM.md](VUC_SIM.md)).

## Tried, doesn't work

- **Wired Android Auto on the bench's USB socket.** The phone on the bench socket (behind the hub) is seen
  (`Protocol AOAA : 2`), but `AndroidAutoApp` refuses it: `isURLInPortUSBOTG ... not OTG deviceURL`. Wired
  AA only accepts the OTG port, USB1 (`ci_hdrc.0`, bus 1), which has nothing on the bench, so the icon
  stays grey. Use wireless AA ([AA_WIRELESS.md](AA_WIRELESS.md)) there.
- **Patching the running process** through `/proc/<pid>/mem` (see the four patches): a half-old thread
  crashes. Patch only from the constructor, before `main()`.
- **Scaling touches in `libnac-aanav.so`** instead of patching the service: right only for the stale
  1280x720 surface (see patch 4).

## Open points

- After the AA service is restarted on its own, the session has no night mode, speed or GPS from the car
  until the app restarts ([ANDROID_AUTO.md](ANDROID_AUTO.md), "The sensor pipe").
- One start where a wired phone in accessory mode (`18d1:2d01`) never answered (`Session discovery
  failed ... CinemoErrorTimeout`), cured by replugging; not reproduced, no log of the phone. If it returns,
  capture the NAC system log (`SYSLOG=1`) and the phone's logcat.
- CarPlay with full screen on: if its status line also goes `SMALL`, the columns hide around it too (no
  iPhone on the bench).
- Priority screens (reverse camera, calls, climate pop-ups), decoder load at 1080p, and that the boot's
  Bluetooth restart doesn't disturb a call or a wireless AA phone.
