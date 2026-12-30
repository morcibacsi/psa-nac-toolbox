# Android Auto on the NAC: directions, track, voice prompts

How Android Auto's directions, track and voice prompts work on the NAC, and what our programs do with
them. Everything here was read from the firmware's files or seen on a NAC, unless it says otherwise.
What isn't confirmed yet is in one list at the end. Addresses and signal numbers are those of
42.01.72.32; the other firmwares are in [FIRMWARE_FILES.md](FIRMWARE_FILES.md).

**In short**

- The NAC speaks Android Auto 1.5. As shipped, no directions reach anything on it: the Android Auto
  service leaves the callbacks for them empty.
- `libnac-aanav.so`, loaded into that service, fills them in. The phone then sends the next turn and the
  distance every 1-2 s while a route runs.
- nac-appserver gives them to the web app (`navigation.json`) and to the car's displays, through the same
  way the NAC's own navigation uses.
- With `LANES=1` the NAC says it speaks 1.6, and the phone also sends lanes, the distance to the
  destination and the arrival time.
- No version in use here sends a speed limit. In Google Maps it is only in the picture.

**The displays named here**

| Name | What |
|---|---|
| bench MATT | the instrument cluster's display on the bench NAC |
| the car's MATT | another unit, in the owner's car (42.01.72.32) |
| MATT_C | in a user's 508 RXH (44.06.44.22), with a head-up display and a JBL amplifier |

## The pieces

| Piece | What |
|---|---|
| `/usr/bin/conn_AndroidAutoProjection.out` | the Android Auto service (Continental), `oip-pi-androidauto.service`, D-Bus `com.contiautomotive.AAPService`, `Type=dbus`, `WatchdogSec=10`, `Restart=on-failure` |
| `AndroidAutoApp` | the NAC's side of it with the screen, `ovip-sys-connsrv-androidauto.service` |
| `/usr/lib/libNmeSDK.so` | Cinemo's SDK: `CinemoCreateAndroidAuto`, C wrappers `ICinemoAndroidAuto_*` |
| `/usr/lib/cinemo/libNmeAndroidAuto.so` | Cinemo's Android Auto, receiver-lib v1.5 |
| `/usr/lib/libGAL.so` | not Google's GAL: the graphics chip's library |

## What the phone can tell the NAC

**On D-Bus already** (system bus, `com.contiautomotive.AAPService`, object
`/com/contiautomotive/AAPService`; `nac-dbusmon` shows them):

| What | Signal | Contents |
|---|---|---|
| Track | `Media.newPlaybackMetadata` | `ssssssuu`: device, song, album, artist, cover file, playlist, seconds, rating; once per track |
| Player | `Media.newPlaybackStatus` | `sisubbb`: device, state (1 playing, 3 paused), the phone's app, position in s, shuffle, repeat, repeat one; every second while playing |
| Audio | `ResourceSynchronization.newAudioStatus` | `siii`: device, stream (3 media), 2, 1 active / 2 not |
| Connection | `CEDevice.newConnectionState` | `siii`: device, type (1 USB), state (1 connecting ... 4 gone), error |
| Bluetooth address | `Phone.newBluetoothPairingRequest` | device, address, method |
| Focus | `newVideoFocusReq`, `newAudioFocusReq`, `newNavigationFocusReq` | the last one comes when a route starts |

**Switched off by the NAC.** Cinemo doesn't register an endpoint whose callbacks are missing, so the phone
never sends its messages: navigation, phone status, notifications, radio, media browser and vendor
extension. The log says it at every link start: `CheckPrerequisites() Missing fnNavigationNextTurn callback
-> navigation endpoint will not be registered`.

**The other way,** the NAC sends the phone the car's data (speed, night mode, location and others), keys and
touches.

## Why no directions arrive

The D-Bus API for them exists: `AAPService.Navigation` has `newNavigationNextTurn`,
`newNavigationNextTurnDistance` and `setNavigationStatusActivation`. They stay silent with a route running,
also with the activation set to 1.

Cinemo's check (`FUN_000444ec` in `libNmeAndroidAuto.so`) needs four callbacks: focus +0x18, status +0x64,
next turn +0x68, distance +0x6c. The service fills its table in `0x45240` and writes 0 into the last two:

```
45364  str r3, [r0, #0x68]   ; r3 = 0: fnNavigationNextTurn
45368  str r3, [r0, #0x6c]   ; r3 = 0: fnNavigationNextTurnDistance
```

**The callbacks:**

```c
void fnNavigationNextTurn(void *ctx, const char *road, int turnSide, int turnEvent,
                          const void *image, int imageLen, int turnAngle, int turnNumber);
void fnNavigationNextTurnDistance(void *ctx, int distanceMeters, int timeToTurnSeconds,
                                  int displayDistance, int displayUnit);
```

| | Values |
|---|---|
| `turnSide` | 1 left, 2 right, 3 unspecified |
| `turnEvent` | 0 unknown, 1 depart, 2 name change, 3 slight turn, 4 turn, 5 sharp turn, 6 U-turn, 7 on-ramp, 8 off-ramp, 9 fork, 10 merge, 11 roundabout enter, 12 roundabout exit, 13 roundabout enter and exit, 14 straight, 16 ferry boat, 17 ferry train, 19 destination |
| `displayUnit` | 0 unknown, 1 metres, 2 km, 3 km (one decimal), 4 miles, 5 miles (one decimal), 6 feet, 7 yards |

- `turnAngle` comes before `turnNumber`, the other way round than in the D-Bus signal. Both are 0 except at
  roundabouts: exits 1, 2 and 3 came as 90, 180 and 270, counter-clockwise from the entry (side 2).
- `displayDistance` is ×1000.
- `SetCallbacks(self, a1, table)` gets the table as its **third** argument, without the context word that
  Cinemo puts in front of its copy. So all offsets are 4 less there: focus +0x14, discovery +0x18, pairing
  +0x3c, next turn +0x64, distance +0x68.
- Function table slots: `ICinemoAndroidAuto` `QueryInterface` +8, `SetCallbacks` +0x18;
  `ICinemoAndroidAutoNavigation` `Start` +0x14, `Stop` +0x18. The phone sends turns without `Start`.

**What the phone sends** (Google Maps):

- A turn and a distance every 1-2 s, also when nothing changed, and from any distance (an exit from 138 km).
- Only the current step, never the one after it. Where the road changes its name, that is the step: event
  2, side 3.
- Focus mode 2 when a route starts and 1 when it ends; the turns stop then.
- A forced stop of Maps on the phone ends the turns until Android Auto connects again.

## The hook: libnac-aanav.so

`nac/apps/aanav/src/aanav.c`, an `LD_PRELOAD` library that works only in the Android Auto service, and not
when `/Data/mnt-wt/custom/aanav.disabled` exists.

1. It has its own `CinemoCreateAndroidAuto`, which gives the real object a copy of its function table with
   our `SetCallbacks`.
2. That one fills in the turn and the distance, only when the table looks as expected.
3. Each callback sends one JSON datagram to `/tmp/nac-aanav.sock` and, with `LOG=1`, writes it to
   `/tmp/nac-aanav.log` (at 512 KB it becomes `.log.1`). `t` is the uptime in ms.

```
{"t":3436255,"type":"turn","road":"Main Street","side":2,"event":4,"number":0,"angle":0,"imageLen":0}
{"t":3436260,"type":"distance","meters":93,"seconds":17,"display":90000,"unit":1}
{"t":3436310,"type":"focus","mode":2}
```

`nac-aanavmon [-t seconds]` prints them.

**Build:** a library inside a firmware program can't bring its own libc. It links against stubs with the
NAC's names (`nac/common/lib_stub.c`), with `-z defs` and without 64-bit `time_t` and file offsets, which
the NAC's glibc 2.18 doesn't have.

**Start:** `start.d/65-aanav.sh` makes the service match `etc/aanav.conf`. It puts `LD_PRELOAD` into a
drop-in in `/run` and restarts the service when something changed. Then the service must stay up for 20 s
with the same pid; if not, the hook is taken out and that build isn't tried again
(`etc/aanav.failed`). At a normal start `nac-aanav.service` sets the same before the service first starts, so
nothing is restarted. The result is in `/tmp/nac-aanav.state`.

**By hand, without installing:**

```sh
D=/run/systemd/system/oip-pi-androidauto.service.d; mkdir -p $D
printf '[Service]\nEnvironment=LD_PRELOAD=/tmp/libnac-aanav.so\n' > $D/50-aanav.conf
systemctl daemon-reload; systemctl restart oip-pi-androidauto.service
# undo: rm $D/50-aanav.conf; systemctl daemon-reload; systemctl restart oip-pi-androidauto.service
```

The phone has to connect after it. The car's data is cut off then, see the next section.

**Settings** in `etc/aanav.conf` (NAC page: Android Auto turns). `LOG`, `STREET_MAP`, `LANE_TEXT`,
`LANE_TEST`, `TRACK_PROJECTION`, `MUSIC_DUCK` and `CLUSTER_OFFSET` work at once. `ENABLED`, `START`,
`TURN_IMAGE` and `LANES` restart the service.

| Key | Default | What |
|---|---|---|
| `ENABLED` | 0 | load the hook, and show the turns on the car's displays |
| `START` | 0 | also call `Start`; the phones tried don't need it |
| `TURN_IMAGE` | 1 | the phone's pictures of the turns |
| `STREET_MAP`, `MAP` | 1 | letters replaced in street names |
| `LANES` | 0 | say 1.6, for lanes and the arrival |
| `LANE_TEXT` | 0 | texts in the lane picture |
| `LANE_TEST` | 0 | show the display's junction pictures |
| `TRACK_PROJECTION` | 0 | send the track in the projection layout |
| `MUSIC_DUCK` | 0 | lower the music at a voice prompt, in ms |
| `LOG` | 0 | log the directions; they have the route's streets in them |
| `CLUSTER_OFFSET` | 0 | only for a firmware that isn't in `sigmap.c` |

### The sensor pipe

The car's data (night mode, speed, GPS) goes to the phone through `/tmp/AndroidAutoPipe`. The service makes
it new at each start and reads it. `AndroidAutoApp` opens it once and writes to it
(`libconn_aap_sensor_provider.so`); when a write fails it neither closes nor reopens it.

**So a restart of the service alone cuts the car's data off until the app restarts,** and Android Auto stays
in day mode. The log then has `sendPipeMessage() write to pipe failed`, and `setReportNightMode` with
`CE_ERR_INTERNAL_ERROR`. `ls -l /proc/$(pidof AndroidAutoApp)/fd | grep AndroidAutoPipe` says `(deleted)`.
"already started" (`CE_ERR_INVALID_REQUEST`) is normal.

`65-aanav.sh` therefore stops the app, then the service, starts the app, restarts Bluetooth, and starts the
service last. At a normal start nothing is restarted, and night mode works in the cars. The service is still
restarted alone by the wireless daemon when it refuses a session (`AA_WIRELESS.md`), and by systemd after a
crash.

### Turn pictures: GET navturn.json

Android Auto has two kinds of directions: type 2 with numbers only, which the NAC asks for, and type 1 with
a picture as well. With `TURN_IMAGE=1` the hook changes what the service writes into Cinemo's settings
(`CinemoCreateMetapool`, `SetValue` at +0x3c, names `CINEMO_METANAME_ANDROIDAUTO_NAVIGATION_*`) to type 1,
256×256, 32 bits.

The phone then sends a 256×256 PNG (RGBA, 2-6 KB) with every turn, and still all the numbers. The latest is
in `/tmp/nac-aanav-turn.img`, and `imageSeq` in the turn counts the changes. At 1.6 there are no pictures.

```json
{"ok":true,"data":{"seq":2,"type":"image/png","width":256,"height":256,"bytes":2769,"png":"iVBORw0KGgo..."}}
```

`seq` is the turn's `imageSeq`. Without a picture `seq` and `png` are `null`.

## Lane guidance: Android Auto 1.6 (LANES=1)

The phone sends lanes only to a head unit that reports 1.6 or later. With `LANES=1` the hook changes three
things in `libNmeAndroidAuto.so` in memory, after checking the bytes there (addresses:
[FIRMWARE_FILES.md](FIRMWARE_FILES.md#android-auto-turns)):

- the minor version in the version request, 5 -> 6, in two places;
- the navigation endpoint's dispatch, which knows only 0x8003-0x8005: ours reads 0x8006 and 0x8007 and keeps
  them from Cinemo;
- the message router ("Rerouting ended the session").

With `LOG=1` every navigation message is in `/tmp/nac-aanav-raw.log`, as hex.

### Lanes arrive at 1.6

The phone changes over completely: no more 0x8004 and 0x8005, only 0x8006 and 0x8007, each about once a
second. 0x8006 (NavigationNotification) at a left turn:

```
1 {                         step
  1 { 1: 7 }                maneuver: 7 turn left (1 depart, 8 turn right)
  2 { 1: "Main Street" }    instruction
  3 { 1 { 1: 4  2: 1 } }    lane: direction 4 = left, recommended
  3 { 1 { 1: 1  2: 0 } }    lane: direction 1 = straight, not recommended
  4 { 1: "Main Street" }    road
}
```

Lanes come left to right, and a lane can have several directions. 0x8007 (distance):

```
1 { 1 { 1: 72  2: "70"  3: 1 }  2: 15 }                      step: 72 m, shown "70", 15 s
2 { 1 { 1: 184497  2: "184"  3: 2 }  2: "3:09"  3: 6592 }    destination: 184.5 km, arrival, seconds
```

Metres are left out when they are 0. `navpb.c` makes the same `turn` and `distance` lines from them as at
1.5, with `maneuver`, `lanes`, `destMeters`, `destSeconds` and `eta` added. `lanes` is text: `,` between
lanes, `+` between a lane's directions, `*` after a recommended one, such as `4*,1+5`.

### The 2-minute start at 1.6

The NAC shows the picture only after the phone's Bluetooth pairing request (0x8001). Android Auto (18.1,
decompiled) holds that request back for 2 minutes when the link is wireless, also through a wireless
adapter, the head unit reports 1.6 or later, and the phone is already paired with the car. Nothing the car
sends ends that wait. By cable, or at 1.5, the request comes at once.

So the hook gives the service the request itself:

- It remembers each real request's address and method in `/Data/mnt-wt/custom/var/aanav-phones`, by the
  phone's label and device name from its service discovery (at most 8 phones).
- 5 s after a service discovery without a request, it calls the service's callback with the remembered
  address. The picture is there a second later: 11 s from plugging in instead of 2 min 14 s.
- The phone's own request comes 2 minutes later and is passed on, without harm.

The first 1.6 connect of each phone still takes the 2 minutes. The label is `Android` for every phone, so
two phones of the same model share one entry.

### Rerouting ended the session

When the phone reroutes it sends 0x8003 with status 3, which exists only since 1.6. Cinemo can't read it
(`Failed to parse proto at .../NavigationStatusEndpoint.cpp:28`) and answers "unexpected message"
(`0x00ff`), and about a second later the session was over.

Now the hook keeps every status above 2 from Cinemo ("navigation status 3 kept from Cinemo" in its log), and
the turns go on; seen in the car.

Any other message Cinemo can't read would get the same answer: `MessageRouter::routeMessage` sends it
whenever an endpoint returns -253. The hook replaces that function by one that only logs and drops such a
message in a running session ("message Cinemo can't read, dropped"). Before the phone's service discovery
the answer on channel 0 stays.

## In nac-appserver: GET navigation.json

nac-appserver (`nav.c`) reads `/tmp/nac-aanav.sock` and passes copies on to `/tmp/nac-aanav.sock.mon`, where
nac-aanavmon listens while it runs.

```json
{"ok":true,"data":{"source":"android-auto","active":true,"messages":51,
 "turn":{"t":5290583,"type":"turn","road":"Main Street","side":2,"event":4,"number":0,"angle":0,"imageLen":0},
 "turnAgeMs":28,
 "distance":{"t":5290584,"type":"distance","meters":26,"seconds":2,"display":30000,"unit":1},
 "distanceAgeMs":27,"focus":2,"focusAgeMs":32902}}
```

`active`: a turn in the last 5 s (`NAV_STALE_MS`) and no focus mode 1 after it. While guiding, the longest
gap between turns was 2.3 s, also standing still. Missing values are `null`.

## The NAC's guidance frames for the cluster

### The frames (PSA MESSAGERIE_HABITACLE_AEE2010 3.44, pp. 1398-1411)

| Frame | Name | Fields |
|---|---|---|
| `0x169`, 8 bytes, 1000 ms | ID_INFO_NAV | `ETAT_NAV` (guidance active), `ETAT_CALCUL` (route being calculated), `NUM_PICTO_PRECONS` (6 bits: 0 straight road, 1/2 fork left/right, 3/4 U-turn left/right, 5 roundabout, 6/7 turn left/right, 8-23 heading S-SSW in 16 steps, 24 flag, 25 stage flag, 26-37 stage flags 1-12, 63 none), `ALT` (14 bits), `PICTO_DRAP_ARRIVEE`, `PICTO_HEURE_ARRIVEE`, `ARRIVEE` (distance to the destination), `DISTANCE_PRECONS` (13 bits: 0x00 = 0 m, 0x01-0x0A = 10-100 m, then 150, 200 ... 800 m, 1 km, 1.2 ... 3 km, 4 ... 8 km, then 1 km steps; 0x1FFF invalid), `HEURE`/`MINUTE` of arrival |
| `0x1E9`, 6 bytes, 500 ms | ID_INFO_NAV_2 | `VITESSE_LIMITE` (km/h, 0xFF invalid), `VITESSE_CONSEIL`, `PICTO_POI_RADAR` and `_2` (speed cameras, danger zones), `DISPO_AFF_VIT`, `DUREE_INFO_TRAFFIC` / `DISTANCE_INFO_TRAFFIC` |
| `0x129`, 7 bytes, 1000 ms | ID_INFO_NAV_3 | `CODE_PAYS`, `DIST_PROCHAINE_INTERS`, `DIST_PROCHAIN_RADAR`, `SOURCE_VITESSE`, `COTE_ROULAGE`, `TYPE_VOIE`, `ZONE_AGGLOMERATION`, `NBR_VOIES_SENS` / `_OPPOSE` |
| `0x229`, multi-frame | ID_EXPORT_NAV_* | by its type: 1 ZOOM (pop-up), 2 NOMRUE (street), 3 LANE |
| `0x3A1`, 7 bytes, 1000 ms | ID_EXPORT_NAV_ROSACE | the instruction for the head-up display: as the pop-up, without type and street |

### Who sends them on the NAC

```
TomTom NavKit -> NavigationApp (/usr/bin/ovip/Nav/NavigationApp, libNavigationAppLogicLib.so)
   -> libAfwNavExport.so: InfoNavMsg, NavZoomMsg, NavNomRueMsg, NavLaneMsg, NavRosaceMsg, ...
   -> SensorFramework: ISensorServer.setSignals(a(iiay))
   -> libCanPlugIn.so -> /dev/vuc_can -> VUC -> CAN (INFODIV)
```

- The export depends on coding: `ERG_OVIP_D9G_BTEL_ATT_DG_EXP_NAV_CSR_000`, `D9H_..._EXP_NAV_CAR_000`,
  `D9I_..._EXP_NAV_JVAR_000`, `DLD_BTEL_DG_EXP_NAV_JVRP16_000`, `DM4_..._EXP_NAV_ILV_000` (speed limit).
- On the link to the VUC a frame is `02 01 <ID, 2 bytes> 08 <8 bytes>`, a multi-frame message
  `02 02 <ID> <length> <data>`.
- **The VUC repeats the last values** of the periodic frames, also after a reboot of the NAC. A multi-frame
  message goes out once per call.
- Nothing of Android Auto goes into this export on its own.

### SensorFramework's API

System bus, `com.contiautomotive.sensor`, `/com/contiautomotive/sensor`:
`ISensorConnection.getSockAddress()` returns an address for one peer-to-peer connection. On it,
`/com/contiautomotive/sensorserver`, interface `com.contiautomotive.sensor.ISensorServer`:

| Member | Signature |
|---|---|
| `setSignals` | `a(iiay)` in: (signal ID, 0, value bytes), 2-byte values high byte first |
| `getSignals` | `ai` in, `a(iiay)` out; only for received signals |
| `getHistory`, `registerFor`, `unRegisterFor` | by signal ID |
| `getSensorInfo`, `getSensorList`, `getDrivingState`, `getCanVersion`, `getControllerList` | |

`dbus-send --peer=<address> --print-reply /com/contiautomotive/sensorserver ...` works. A new address
sometimes refuses the connection; the next one works.

| Frame | Signals | In order |
|---|---|---|
| `0x169` | 90-99 | ETAT_NAV, ETAT_CALCUL, NUM_PICTO_PRECONS, ALT (2 bytes), PICTO_DRAP_ARRIVEE, PICTO_HEURE_ARRIVEE, ARRIVEE (2), DISTANCE_PRECONS (2), HEURE, MINUTE |
| `0x1E9` | 153-159 | VITESSE_LIMITE, VITESSE_CONSEIL, PICTO_POI_RADAR, DISPO_AFF_VIT, PICTO_POI_RADAR_2, DUREE_INFO_TRAFFIC, DISTANCE_INFO_TRAFFIC |
| `0x129` | 21-29 | the fields above |
| `0x3A1` | 296-322 | FIN_CONSIGNE, DISTANCE_CONS, SEG_DEC_1-8, SEG_ANGLE_1-15, SEG_MQ_RP, NUM_PICTO_CONS |
| `0x229` LANE | 919-942 | TYPE_INFONAV (3), LANE_GUID_1-8, CARREFOUR, JUNCTION_VIEW, SEG_DEC_1-8, DISTANCE_CONS, PICTO_BIFURCATION, FIN_CONSIGNE, NOM_SORTIE, PANNEAU |
| `0x229` NOMRUE | 943-945 | TYPE_INFONAV (2), ZONE_CARTO, NOM_RUE (UTF-8, at most 72 bytes) |
| `0x229` ZOOM | 946-974 | TYPE_INFONAV (1), FIN_CONSIGNE, DISTANCE_CONS, SEG_DEC_1-8, SEG_ANGLE_1-15, SEG_MQ_RP, NUM_PICTO_CONS, NOM_RUE |

- **Each `0x229` message needs a call of its own.** In one call with `0x169`'s signals it is accepted but
  never sent.
- **`0x0A9`** (the NAV2 variants, 975-1001) is refused: "One or more signals are not supported by
  setSignals".
- The numbers move on other firmwares:
  [FIRMWARE_FILES.md](FIRMWARE_FILES.md#display-signal-numbers).

### First own frame

A right turn in 100 m, for a check by hand (`test_cluster.c` has the same bytes): signals 90-99 = `01`,
`00`, `07`, `3F FF`, `00`, `00`, `3F FF`, `00 0A`, `1F`, `3F`. On the bus: `87 3F FF 3F FF 00 57 FF`. The
"no guidance" frame is `00 3F FF 3F FF FF FF FF`.

## The sender in nac-appserver

`cluster.c` sends while Android Auto guides, only what changed, over a peer connection of its own.

| `0x169` field | From Android Auto |
|---|---|
| ETAT_NAV | 1 while `active`, 0 when it ends |
| NUM_PICTO_PRECONS | depart, straight, name change -> 0; turns -> 6 left / 7 right; U-turn -> 3 / 4; fork, ramps, merge -> 1 / 2; roundabout -> 5; destination -> 24 |
| DISTANCE_PRECONS | metres -> the nearest value in PSA's table |
| ARRIVEE, HEURE, MINUTE | at 1.6, see "The arrival in 0x169"; else invalid |
| the rest | invalid or 0 |

- When the guidance ends (focus mode 1, 5 s without a turn, or `ENABLED=0`) it sends the "no guidance" values
  and an empty street once. Without guidance it sends nothing.
- **Letters:** the bench MATT has no ő and ű and shows "_". `STREET_MAP=1` replaces them by ö and ü. The
  table is in the `MAP=from>to` lines; `MAP=` alone means none.
- `nac-clustertest` sends any of this by hand, for example `--picto 7 --meters 300 --dest 21736 --eta 12:21`,
  `--sig 95=01` for single signals, `--picto -1` to end it. Not while Android Auto guides.

### The pop-up (0x229 ZOOM)

It shows each maneuver for 4 s at 1 km, and again from 400 m until it changes. FIN_CONSIGNE 0 closes it;
a street name alone doesn't.

- **The picture is drawn from segments** 22.5° apart, counter-clockwise from the entry at the bottom: 4
  right, 8 straight on, 12 left. Values: 0 off, 1 plain, 2 arrow. Only one arrow head is drawn.
- **NUM_PICTO_CONS must be 0** for that. With a fixed pictogram the MATT shows neither arrow nor bar.
- Ordinary turns: right 4, slight 6, sharp 2, ramp and fork 6, merge 7, left mirrored, with 8 plain, as
  TomTom draws them. Roundabouts: SEG_MQ_RP 1 and the exit's angle / 22.5.
- **The bar** (SEG_DEC) is full down to 50 m and then goes out from the first segment: `FF 7F 3F 1F 0F 07 03
  01 00`. Between the phone's distances it counts on at the last speed, for at most 3 s.
- "Straight" steps have no pop-up.

With `LOG=1`, `/tmp/nac-custom/60-appserver.log` says when and why it opens and closes.

### The head-up display: 0x3A1

The head-up display gets `0x169` and `0x3A1`, not `0x229`. `0x3A1` is the pop-up without type and street.

- **TomTom** sends it together with the pop-up. In a user's 508 (40-50 km/h) both opened at 250 m, or at once
  when a new route began closer, and closed 4-12 s after 0 m.
- **The sender** starts earlier, when the turn is 2.4 km away, the most that DISTANCE_CONS can say, and goes on
  until the maneuver changes. The pop-up on the MATT keeps its own rule. While both show, they have the same values.
- It shows the arrow, the distance and the bar, and only while `0x169` says the guidance is active.
- The end is `1A 00 00 00 00 00 00`.
- While lanes show, it goes on with the distance and the bar.
- On a firmware that isn't in `sigmap.c` it isn't sent when `CLUSTER_OFFSET` is above 0.

### Lanes on the MATT

`0x229` LANE, 25 bytes without texts. The sender sends it while the pop-up would be open and the step has
lanes, as TomTom does at a motorway exit: `0x169` then has no arrow (63) and no distance, the bar is in this
message, and no ZOOM is sent, since a ZOOM takes the lanes' place.

- LANE_GUID: 1 no lane. The lane to take: 6 straight, 7 left, 8 right, 9 U-turn right, 10 U-turn left. Other
  lanes: 11 straight, 12 left, 13 right, 14 U-turn left, 15 U-turn right. At most 8, centred.
- PICTO_BIFURCATION: 1 exit right, 2 exit left, 3 fork, else 0. JUNCTION_VIEW stays 0.
- The end: every lane 1, bar 0, distance 31, FIN_CONSIGNE 0.

**CARREFOUR picks one of nine fixed pictures.** The car's MATT draws these, with the same road for two and
three lanes, so it doesn't draw the lanes themselves. NavigationApp's own table has other meanings for 4-9.

| CARREFOUR | Branches off the road straight on | Blue arrow |
|---|---|---|
| 1 | left, exit sign | left |
| 2 | right, exit sign | right |
| 3 | right | right |
| 4 | left | left |
| 5 | left and right | straight |
| 6 | left and right | right |
| 7 | left and right | left |
| 8 | left | straight |
| 9 | right | straight |

- The sender picks by the lanes' directions and the way to take (`cluster_lane_crossroad`). Left and right
  without straight on has no picture; 6 and 7 stand in. When all lanes go the same way there is none, and the
  pop-up stays.
- The MATT_C draws the pictures too. The bench MATT draws only a simple junction, also from TomTom's own
  frames, so lanes can't be judged there.
- `LANE_TEST=1`, switched on without a route, shows pictures 1-9 for 5 s each, twice.

**Texts** (`LANE_TEXT=1`): PANNEAU is the large blue panel on top and gets the street. NOM_SORTIE (15 bytes)
is the narrow bar under it and gets what is left and the arrival time, `1.5 km 13:55`.

### The arrival in 0x169

At 1.6 the sender fills in ARRIVEE from `destMeters`, and HEURE and MINUTE from `eta` ("12:21" or
"1:09 PM").

- ARRIVEE: whole kilometres are their own number; 10-800 m, 1.2-1.8 km and 2.2-2.8 km start at 0x2710.
- Both arrival pictograms stay 0, as TomTom sends them.
- **The MATT_C doesn't show the arrival time, from TomTom either.** TomTom sent it there with HEURE `11`,
  MINUTE `0C` (17:12) and ARRIVEE `00 5B` (91 km).

### The NAC's own navigation writes over ours

Without a route of its own, NavigationApp still follows the car. It sends `0x169` with ETAT_NAV 0 and a
compass heading, and `0x229` with the current street. They are the same signals as ours and the last one
wins, so our pop-up came and went while driving.

**So it is muted while Android Auto guides** (`navmute.c`). Each display message goes out through a `send()`
in `libAfwNavExport.so` with one call in it, at +0x28. nac-appserver replaces that call by a NOP
(`e320f000`) through `/proc/<pid>/mem` for `0x169` and the three `0x229` messages, and puts it back
afterwards (addresses: [FIRMWARE_FILES.md](FIRMWARE_FILES.md#quieting-tomtom-and-the-speed-limit)).

- The words around the calls are checked first; on an unknown build nothing is written.
- NavigationApp isn't restarted and nothing on the disk changes. It is looked at again every 2 s.
- It is undone when the guidance ends, with `ENABLED=0`, at the end of the service, and at its next start if
  it was killed.
- In the system log the muted messages are `NavExportLib_TX: Failed to send frame`. That is what the cars'
  logs show while Android Auto guides.
- Where it can't be muted, everything shown is sent again: every 0.4 s with a pop-up, every 0.9 s without.

## Media: the active source and Android Auto's track

nac-appserver (`media.c`) listens to two services on the system bus:

- **The audio manager** (`com.contiautomotive.Multimedia.AudioManager`,
  `/com/contiautomotive/Multimedia/AudioManager`, `org.genivi.audiomanager.CommandInterface`):
  `GetListMainSources`, `GetListMainSinks`, `GetListMainConnections`, and the signals `NewMainConnection`,
  `MainConnectionStateChanged` and `RemovedMainConnection`. State 2 is connected. Sources: 1 radio, 39
  Android Auto's media, 48/49 USB, 50 Bluetooth, 51 iPod.
- **The Android Auto service,** for the track and the player (the first table above).

`GET media.json`:

```json
{"ok":true,"data":{"source":{"id":39,"name":"SRC_AAP_MEDIA","androidAuto":true},
 "androidAuto":{"connectionState":2,"audioActive":true,"playing":true,"state":1,
  "app":"AIMP","positionSec":32,"shuffle":false,"repeat":false,"repeatOne":false,
  "statusAgeMs":652,"song":"Title","artist":"Artist","album":"Album","playlist":null,"durationSec":291,
  "art":"/tmp/androidauto/media/AAP_IMG_1796105348.png","metadataAgeMs":17525}}}
```

After a restart of nac-appserver the track is known only from the next one on.

**The cover, `GET mediaart.json`:** the file in `art` as base64, like `navturn.json`, with `art` to compare.
The service writes a new 256×256 PNG for each track and deletes old ones, so the file can be gone; `png` is
`null` then. A placeholder comes first and the real cover 10-25 s later, as new metadata. Only a PNG up to
512 KB directly in `/tmp/androidauto/media` is read.

**Cars with an external amplifier:** the music goes to `SINK_MAIN_EXTERN` (2) there and not to
`SINK_MAIN_INTERN` (1). `libAudioServicesPlugin.so` decides by the HiFi telecoding
(`ERG_OVIP_BT6_BTEL_ATT_DG_HIFI_000`: 2, 4, 5 and 6 are external). Both count as the main one.

### The track on the MATT: 0x328

**ExportController** (`/usr/bin/ExportController`, DLT app `ECtl`) sends `0x328`, by source:

| Layout (first nibble) | Sources | Signals |
|---|---|---|
| 0 radio | 0 | 1055 = 0, 1056-1063 (band, frequency, ...), 1064 station |
| 1 phone | 13 | 1065 = 1, 1066, 1067, 1068 text |
| 2 media | 1-7 | 1069 = 2, 1070 type (0 CD, 1 changer, 2 iPod, 3 USB, 4 Bluetooth, 5/6 AUX), 1071 mute, 1072-1075, 1076 track, 1077 count (2 bytes), 1078 text |
| 4 projection | 8-12, 15 (10 = Android Auto) | 1080 = 4, 1081 = 7 for Android Auto, 1082 mute, 1083 = 0, 1084 text |
| 3 off | 14, 17 | 1079 = 3 |

For Android Auto the NAC sends the projection layout with the app's name, "Android Auto: AIMP", and never the
track. The bench MATT ignores that layout and keeps showing the radio; the MATT_C draws it.

**So `cluster.c` sends the track in the media layout, as USB,** each time it changes: 1069 = 2, 1070 = 3,
1071-1075 = 0, 1076 and 1077 = `FF FF`, 1078 the text.

- The text is "Title - Artist". The bench MATT shows its first 46 characters, up to the first 0, without
  scrolling. A longer title is shortened so that the artist (at most 20 characters) still shows.
- **Only while Android Auto is the source.** With the radio playing the MATT takes the frame and shows
  nothing.
- It works whenever the Android Auto turns app is installed, also with `ENABLED=0`. Not on a firmware that
  isn't in `sigmap.c` until `ENABLED` or `CLUSTER_OFFSET` is set, and not next to feature 10 of NAC UNCHAINED,
  which shows the track too.
- `TRACK_PROJECTION=1` sends it in the projection layout instead. The MATT_C then shows a music note with
  it, the bench MATT no title.

### The NAC writes over the track

At each track change the NAC sends its own text up to four times within about 0.2 s, and the MATT_C then
shows "Android Auto: <app>" instead of the title.

So that text is muted while ours shows (`exportmute_set` in `navmute.c`). ExportController sends nothing when
its frame builder answers below 0, so its call goes to four instructions of ours first:

```
cmp   r1, #10      ; Android Auto
mvneq r0, #0       ; -1: nothing to send
bxeq  lr
b     <the builder>
```

- Only Android Auto's text is kept back; radio, USB and calls are built as before.
- The four instructions are in the unused end of the program's last code page, in memory only, and the code
  is checked first (addresses:
  [FIRMWARE_FILES.md](FIRMWARE_FILES.md#quieting-the-nacs-own-text-for-android-auto)).
- Muted only once our title went out; the title goes out once more 0.5 s later. Looked at again every 2 s,
  and undone with another source or at the end of the service.
- Where it can't be muted, our title is sent again after 0.5 s and then every 5 s.

### The volume jumps at a prompt with an external amplifier

With an external HiFi amplifier (HiFi telecoding 5, JBL) the music got much louder for a moment when a
navigation prompt started.

- **The amplifier has one volume** (`NIV_VOL`, set by `/usr/bin/ovip/Audio/ExternalAmpDelegate`, DLT app
  `EAD`). A prompt moves it from the music's level to the voice's, 3 -> 8 in the user's logs, 0.06-0.2 s after
  the prompt starts.
- **The phone lowers its music later,** mostly after 0.2-0.5 s, at most about 0.75 s. In between, the music
  plays at the voice's volume. A longer mute of the amplifier doesn't help and cuts words off.
- Without such an amplifier the NAC lowers the music itself (`Main_Vol_Att(17)`); with one it only sets
  `External_Ducking(36)`.

**`MUSIC_DUCK`** (ms, 0-3000, 0 = off) lowers the music itself at a prompt (`duck.c` and `aanav.c`).
**With 800 the bursts were gone in the user's car.**

- Cinemo's `libNmeAudioDevice.so` plays the music on `hw:imxesai,1` and each voice prompt on
  `hw:imxspdif,0`, both in the Android Auto service. The hook has its own `snd_pcm_open`, `snd_pcm_close`,
  `snd_pcm_writei` and `snd_pcm_mmap_writei`, which call the real ones.
- When the voice's device is opened, the music's samples go down by 20 dB within 10 ms. After the set time
  they come back over 300 ms. Only 16-bit music in one or two channels is changed, never the voice.
- An announcement can have several parts, 3-17 ms apart, each with its own opening of the device. A part that
  starts within 200 ms of the last one's end doesn't lower the music again, since the phone still has it low.
- Between the parts the amplifier still goes 8 -> 3 -> 8, for about 0.4 s.
- With `LOG=1`, `/tmp/nac-aanav.log` has `music at a prompt` for each prompt: the music's level as the phone
  sent it, every 50 ms. It shows when the phone lowers it, so how long `MUSIC_DUCK` has to be.

## Reading the logs (DLT)

The services log to `dlt-daemon` (TCP 3490). It keeps 10 MB while no client is connected. **That is full 42 s
after boot, and everything later is dropped,** so a problem has to be recorded while it happens. The kernel's
messages (`SYS`/`KMSG`) and the journal (`SYS`/`JOUR`) go through it too.

**nac-appserver records it** with `SYSLOG=1` in `etc/appserver.conf` (NAC page: **Logs**):
`/tmp/nac-syslog/syslog-NNNN.dlt.gz`, 16 MB each before compression, the newest 64 MB kept. It takes about 1 %
of one core. **Copy logs to USB** brings the files along. Read them with DLT Viewer (unpack first; `zcat` of
several in order is one valid file). The timestamps are the uptime in seconds, the same clock as `t` in the
hook's logs.

**By hand:** the NAC's firewall rejects port 3490 even on `lo`, so open it only for the read:

```sh
RO="-o lo -p tcp --sport 3490 -j ACCEPT"; RI="-i lo -p tcp --dport 3490 -j ACCEPT"
iptables -w -I OUTPUT 1 $RO; iptables -w -I INPUT 1 $RI
dlt-receive -a 127.0.0.1 > /tmp/dlt.txt & p=$!; sleep 25; kill $p
iptables -w -D OUTPUT $RO; iptables -w -D INPUT $RI
grep -a "\[CONN\]\[AAP\]" /tmp/dlt.txt
```

| App | What |
|---|---|
| `AAP-` (context `409-`), `AAPL` | the Android Auto service, and the app's logic |
| `NAVS` (context `SSNE`) | NavigationApp's display messages, each signal with its number and value |
| `ECtl` | ExportController |
| `EAD` | the external amplifier |

Why a session ended, around that time:

| In the log | Means |
|---|---|
| `SYS`/`KMSG`: `USB disconnect`, resets, errors on the phone's port, before the end | cable, port or the phone's USB |
| `No PingResponse within time received`, no USB message before it | the phone went silent |
| `REMOTE_DISCONNECT`, `OnByeByeRequest` | the phone ended it |
| `DISCONNECT_SESSION`, `onEndSession reason` | the NAC ended it |
| a new pid of `conn_AndroidAutoProjection.out`, a crash report | the service crashed or was restarted |

## Not confirmed yet

- `MUSIC_DUCK` leaving the later parts of an announcement alone: only in an emulator, not in a car.
- The router's dropping of messages other than the rerouting status: it is in place in the car, but no such
  message has come.
- `MUSIC_DUCK` above 0 on a firmware other than 44.06.44.22.
- The head-up display at roundabouts and while driving.
- Roundabouts in left-hand traffic (side 1): the angle is taken as mirrored.
- Miles and yards: distances always go to the displays as metres.
- Whether the MATT_C shows the arrival time with PICTO_HEURE_ARRIVEE 1 or another coding.
