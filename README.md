# PSA NAC Toolbox

Apps and tools for the **NAC** head unit in Peugeot, Citroën, DS and Opel cars (PSA /
Stellantis): wireless and full-screen Android Auto, volume by swipe, remote view of the
screen, SSH, firmware backup and more.

You can connect to a jailbroken NAC over its UART console, or over a WebSocket relay or SSH once it's set up.

You have several methods to jailbreak the NAC:

* [open-my-nac](https://github.com/ludwig-v/open-my-nac) by ludwig-v
* [NAC shell bridge](https://github.com/morcibacsi/nac-shell-bridge) which creates a WebSocket relay to the shell on the NAC
* [RP2040 based uart gadget](https://github.com/morcibacsi/nac-uart-gadget) which creates a passwordless root on the UART on the NAC

![Android Auto with Google Maps across the full width of a NAC's screen, on a test bench](docs/images/android-auto-fullscreen.jpg)

It has two parts:

- **Apps that run on the NAC.** They start at boot, each has its own on/off switch, and
  they can be updated from a USB stick.
- **The NAC manager**, a terminal program for a Windows PC. It sets the NAC up over its UART
  (serial) console, then works over SSH.

The manager can also install the features of [**NAC UNCHAINED**](#nac-unchained), a separate
project by Omelnyk55.

> NAC here is the car's infotainment unit (made by Continental), not network access control.

## Apps for the NAC

| App | What it does |
|---|---|
| **Wireless Android Auto** | Android Auto without the cable, over the NAC's own Wi-Fi hotspot ([notes](docs/research/AA_WIRELESS.md)) |
| **Android Auto full screen** | Uses the whole 1920x720 screen instead of a window in the middle ([notes](docs/research/AA_FULLSCREEN.md)) |
| **Outside temperature in Android Auto** | Keeps the outside temperature on the screen in a small box over Android Auto; on 1920x720 screens together with full screen, which hides the NAC's own ([notes](docs/research/AA_FULLSCREEN.md#the-outside-temperature-over-android-auto)) |
| **Android Auto turns** | Shows the next turn from Android Auto on the display in the instrument cluster, if that supports it, and the title of the track that plays ([notes](docs/research/ANDROID_AUTO.md)). Experimental, off by default: for cars with a HiFi amplifier where the music gets loud for a moment when a voice prompt starts, lowers the music at that moment; it worked in one user's car |
| **Swipe volume** | Drag along the top bar of the screen to change the volume |
| **Speed limits** | Sends the speed limit from OpenStreetMap instead of the old TomTom map; you make and renew the map yourself ([guide](docs/guides/SPEED_LIMITS.md)) |
| **Texts** | Your own words in the NAC's interface, for example for the scents of the air freshener ([guide](docs/guides/TEXTS.md)) |
| **App service** | Serves the web app of a separate VAN/CAN bridge project, and the NAC settings page, from the NAC itself ([notes](docs/development/WEBAPP_ROADMAP.md)); the settings page can also open on a phone ([guide](docs/guides/NAC_PAGE_ON_PHONE.md)), and is in English, Hungarian, Polish and Russian ([add your language](docs/guides/TRANSLATING.md)) |
| **USB updater** | Installs, updates and removes the apps from a FAT32 USB stick ([guide](docs/guides/USB_UPDATES.md)) |
| **Update unlock** | Lets the NAC install a firmware again when its secure clock has drifted so far that the update's certificate looks expired, and can allow an older or same-version firmware to be reinstalled ([notes](docs/development/SECURE_TIME_UPDATE_FIX.md)) |

![The next turn from Google Maps on the instrument cluster: the lane to take, the distance to the turn, the distance left and the arrival time, next to Android Auto on the NAC's screen](docs/images/android-auto-turns.jpg)

*Android Auto turns in the car.*

The turns show on the **MATT**, the display in the instrument cluster, and the car's MATT has to
support them. What it draws depends on the type: one MATT we tried shows the turns but no lanes.
The app also sends the turns to a **head-up display**; that worked in one user's car.

### Which firmware they work on

| App | 42.01.<br>72.32 | 42.03.<br>31.32 | 42.03.<br>33.42 | 44.02.<br>13.12 | 44.02.<br>16.52 | 44.06.<br>44.22 | 44.07.<br>05.22 | 44.07.<br>33.32 |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| Wireless Android Auto | ✅ | 🟡 | 🟡 | 🟡 | 🟡 | 🟡 | ✅ | 🟡 |
| Android Auto full screen | ✅ | 🟡² | 🟡² | ❌ | ❌ | ❌ | ❌ | ❌ |
| Outside temperature in Android Auto⁵ | ✅ | 🟡 | 🟡 | 🟡 | 🟡 | 🟡 | ✅ | 🟡 |
| Android Auto turns | ✅ | 🟡 | 🟡 | 🟡 | 🟡 | ✅ | 🟡¹ | 🟡 |
| Swipe volume | ✅ | 🟡 | 🟡 | 🟡 | 🟡 | 🟡 | 🟡 | 🟡 |
| Speed limits | ✅ | 🟡 | 🟡 | 🟡 | 🟡 | 🟡 | 🟡 | 🟡 |
| Texts³ | ✅ | 🟡 | 🟡 | 🟡 | 🟡 | 🟡 | 🟡 | 🟡 |
| App service | ✅ | 🟡 | 🟡 | 🟡 | 🟡 | ✅ | ✅ | 🟡 |
| USB updater | ✅ | 🟡 | 🟡 | 🟡 | 🟡 | 🟡 | ✅ | 🟡 |
| Update unlock⁴ | ✅ | 🟡 | 🟡 | 🟡 | 🟡 | 🟡 | 🟡 | 🟡 |

✅ tried on a NAC · 🟡 should work, not tried · ❌ doesn't work yet, stays off

¹ The turns were received and sent to the car's displays, but nobody has confirmed that they show there. The lanes were not tried.<br>
² Needs a release newer than v26.<br>
³ Needs a release newer than v26.<br>
⁴ The write was tried on one NAC; the verifier, keys and time service it uses are identical in all the firmwares above, so 🟡 here is more certain than usual.<br>
⁵ Needs a release newer than v29. On 1920x720 screens it needs full screen, so not on the 44s there; without full screen the NAC shows the temperature itself. Tried on 42.01.72.32 with 1920x720 and on 44.07.05.22 with 800x480.

🟡 means that nothing in that firmware's files speaks against it, but nobody has run the app
there. This is least certain for Swipe volume: the touch and button drivers it uses differ
between firmwares, and only their presence was checked. 🟡 needs release 21 or newer: older ones lack the changes for the
other firmwares. An app that changes the NAC's own programs in memory checks them first, and
leaves them alone when they differ. Your NAC's version is on the manager's Dashboard. If you
try an app on a 🟡 firmware, please open an issue and say how it went.

Details, and what a firmware that isn't listed needs: [FIRMWARE_FILES.md](docs/research/FIRMWARE_FILES.md).

You can switch the apps on and change their settings on the car's screen, on the **NAC Toolbox**
page. The App service provides it, and it opens from the bridge's web app.
For the page to open as the browser's start screen, the NAC's start-page coding value
(URL_PSA, in zone 0110) has to point at it:
```file:///Data/mnt-wt/custom/share/appserver/nac-page.html```.
The manager writes this for you — **Tasks → Browser: set start page** sets it on-device
and shows the current value, with no telecoding tester (it briefly opens the diagnostic
session the secured coding store checks; see
[SELF_TELECODING.md](docs/research/SELF_TELECODING.md)).

![The NAC Toolbox page on the NAC's screen, with tiles for Android Auto, Speed limits, Personalise, Updates, Logs and App service](docs/images/nac-toolbox-settings.png)

**From your phone:** the same page opens in a phone's browser on the bridge's Wi-Fi, once **Phone and PC
access** is on. There it can also install the newest release straight from GitHub, without a USB stick, and
download the logs ([guide](docs/guides/NAC_PAGE_ON_PHONE.md)).

**Logs you can share more safely:** names, addresses, networks and positions are replaced in a copy of the
logs unless you ask for them. The filter only removes what it knows, so look through the files before you
send them to anyone ([what is removed and what stays](docs/guides/USB_UPDATES.md#private-data-in-the-logs)).

**Try things on your PC first:** under **Logs → Dump the NAC** the page copies the NAC's whole system to
a USB drive (about 6 GB, FAT32), in the format of the
[PSA NAC Emulator](https://github.com/DrumSlayers/psa-nac-emulator). No PC is needed for that. The dump
has personal data in it: don't share it.

**It speaks your language:** the page follows the language set on the NAC, also when you change it
while the page is open. It's in English, Hungarian, Polish and Russian so far, or choose one yourself
under **Settings → Language of this page**. To add yours, see the
[translation guide](docs/guides/TRANSLATING.md): it's mostly translating one text file.

![The same NAC Toolbox page in Polish](docs/images/nac-toolbox-settings-pl.png)

## NAC UNCHAINED

[**NAC UNCHAINED**](https://github.com/Omelnyk55/nac_unchained) by Omelnyk55 is a popular set of
add-ons for the NAC. It's a separate project, and the NAC manager can install, update and
remove its features for you, without copying files or typing commands:

| | Feature | What it does |
|:-:|---|---|
| 01 | **Android Auto AutoStart** | Android Auto starts by itself when you plug the phone in |
| 02 | **Wireless Android Auto and CarPlay** | Both without a cable, over the NAC's own Wi-Fi hotspot. CarPlay also shows the song, and with 06 the turns on the cluster |
| 03 | **True Fullscreen** | Android Auto and CarPlay across the whole screen |
| 04 | **Cluster Nav From Phone** | The Android Auto map on the instrument cluster, cut from the main screen |
| 05 | **Speed And Touch** | Smoother picture and faster touch, Android Auto at 60 fps, a CarPlay map you can drag |
| 06 | **AA Proxy Cluster Map** | The phone's own navigation picture on the instrument cluster |
| 07 | **Debloating** | Less processor load: some diagnostics services don't start |
| 08 | **Rear Camera Tweaks** | The rear camera on the whole screen, sharper and smoother. With two cameras, front and rear, the picture is only stretched, and the author says nobody has tried that in a car yet |
| 09 | **Themes Menus** | Changed and new themes |
| 10 | **Misc Stuff** | The "Navi" key opens Android Auto or CarPlay while one runs, the "Car" key held turns the camera on in cars with two cameras, the CarPlay track and cover on the cluster, Android Auto's track on older clusters, and covers that no longer fill up the NAC's memory |

*04 and 06 are alternatives: only one of them can be installed. The
[author's page](https://github.com/Omelnyk55/nac_unchained) has the current list and what's new.*

> [!WARNING]
> - **Read the author's page first:** it says which NAC units, firmware versions and cars the
>   features are for. **Don't install them on a unit it doesn't support**, such as a Wave 2: the
>   author warns that this can brick it.
> - **Mixing features from different sources can have unwanted side effects.** The manager
>   refuses the clashes we know of between NAC UNCHAINED and our Android Auto apps, but not
>   every combination has been checked.

**To install:** connect over SSH, open **Tasks → External patches → NAC UNCHAINED**, press
**Download newest**, choose the features and press **Install**, then **Reboot**. The manager downloads
the author's release from GitHub, runs the author's own installers, and refuses firmware that a
feature isn't made for. More in the [manager's README](manager/README.md#external-patches-nac-unchained).

This needs a release newer than v26. Installing through the manager **hasn't been tried on a
supported NAC yet**: if you try it, please open an issue here and say how it went. Problems with a
feature itself belong on the [NAC UNCHAINED page](https://github.com/Omelnyk55/nac_unchained/issues).
Its licence (PolyForm Noncommercial 1.0.0) allows noncommercial use only.

## Tools on the PC

![The manager's Dashboard, connected to a NAC over SSH, with its firmware version and device details](docs/images/dashboard.png)

- **SSH** on the NAC, once or at every boot
- **Live view:** the NAC's screen in your browser, with remote touch
- **Screenshots** of the NAC's displays
- **Firmware backup** to the PC or a USB drive, with SHA-256 checks
- **Dump for the [PSA NAC Emulator](https://github.com/DrumSlayers/psa-nac-emulator)**, to the PC or a USB
  drive ([how](manager/README.md#dump-for-the-nac-emulator))
- **Monitor:** CPU, memory, network, Wi-Fi and processes
- **CAN and ELM327:** watch the CAN messages the NAC receives, and use a Bluetooth ELM327
  adapter paired with the NAC
- **Files, firewall, services and browser** on the NAC

The [manager's README](manager/README.md) describes them all.

The **live view**, with the NAC's screen in a browser. Clicks and drags on it are touches on the NAC:

![The live view page in a browser, showing the NAC's Connectivity screen](docs/images/browser-live-view.png)

The **Monitor** tab, with the NAC's load, Wi-Fi signal, free space and processes:

![The Monitor tab, showing CPU, memory, network, filesystems and the process list](docs/images/monitor.png)

## Before you start

- **You need access to the NAC's UART console** for the first setup. Once SSH is set to
  start at every boot, the cable is no longer needed.
- **You can damage your head unit.** You do this at your own risk. Make a firmware backup
  before you install anything.
- **SSH has no password.** The bundled server lets `root` in with a blank password, and with
  *Keep after reboot* the port is open to any address by default. Use it only on a network
  you trust.
- **The USB updater trusts the stick.** Anyone who can plug one into the car can install
  programs on the NAC.

## Getting started

The easiest way is the ready-made Windows program; it doesn't need Python:

1. Download `nac-manager-<number>.zip` from the
   [latest release](https://github.com/morcibacsi/psa-nac-toolbox/releases/latest).
2. Unpack the whole zip, and keep the `payload` folder next to `nac-manager.exe`: it has the files
   for the NAC.
3. Start `nac-manager.exe`. Windows may warn about an unknown publisher, because the program isn't
   signed.

Or run it from a checkout of this repo, with Python 3.11 or newer:

```powershell
cd manager
pip install -e .
python -m nac_manager
```

Then, in the manager:

1. Connect to the NAC's serial port on the **Dashboard**.
2. In **Tasks → Connect**, run **Set up SSH access**. Tick **Keep after reboot** if you want
   to install apps: they need it to start at boot.
3. Run **Back up firmware**.
4. Install the apps you want from **Tasks → Apps & updates** and **Tasks → Android Auto**. Each
   one's switch is in its settings there.

![The Tasks tab, with the apps and their versions under Apps & updates](docs/images/tasks.png)

If the manager can't be used, SSH can also be [set up by hand](docs/manual-ssh/README.md).

## What's in the repo

| Folder | |
|---|---|
| [`manager/`](manager/README.md) | Windows application, device communication and tests |
| [`nac/apps/`](nac/apps) | Each app's code, scripts, settings and USB file list |
| [`nac/webapp/`](nac/webapp/README.md) | Settings page served by the NAC |
| [`nac/`](nac/BUILD.md) | System files, standalone tools, common C code and prebuilt ARM programs |
| [`tools/`](tools) | PC build, packaging and bench utilities |
| [`can_table/`](can_table/README.md) | Table of the AEE2010 CAN frames the NAC sees |
| [`docs/research/`](docs/research) | Firmware notes and experiments |
| [`docs/development/`](docs/development) | Development plans and environment notes |
| [`docs/manual-ssh/`](docs/manual-ssh/README.md) | Setting up SSH without the manager |

[CAN.md](docs/research/CAN.md) describes how CAN messages reach the NAC's own programs.
[FIRMWARE_FILES.md](docs/research/FIRMWARE_FILES.md) lists the firmware files the apps patch, for
supporting other firmware versions.

## Building and testing

Run these commands from the repository root with Python 3.11 or newer.

```powershell
python -m pip install -e "./manager[dev]"
python tools/run_tests.py
python nac/nac_payload.py
python tools/make_usb_update.py --list
```

`python tools/build_exe.py` makes the manager for Windows without Python:
`dist/nac-manager-<version>.zip`, with `nac-manager.exe` and the files for the NAC in the
`payload` folder next to it. Unpack the whole zip and start the .exe. The folder must stay next
to it, and the manager keeps its backups, screenshots and `config.toml` there too.
`python tools/make_release.py <number>` makes that and the apps as one release; see
[RELEASES.md](docs/development/RELEASES.md).

The manager and [USB builder](docs/guides/USB_UPDATES.md) assemble `payload/`
automatically. It mirrors the NAC filesystem and is safe to regenerate. Edit
the inputs under `nac/`. The checkout includes the [ARM programs](nac/BUILD.md)
and [built settings page](nac/webapp/README.md), so installing apps requires
neither a cross-compiler nor Node.js.

If upgrading an old checkout, reinstall the editable manager from its new
location. Keep local settings and history in `manager/`. Close the manager
before moving an existing `config.toml`, `nac_journal.db*`, backups, screenshots
and relay logs from `nac-uart-manager/`. USB releases now go in the root `dist/`.

This project is not affiliated with or endorsed by Stellantis, its brands or Continental.


## Notice

:warning: The software is provided "as is", without warranty of any kind. Use it at your own risk.

SERIOUSLY, YOU CAN DAMAGE YOUR HEAD UNIT IF YOU DON'T KNOW WHAT YOU'RE DOING. I HAVE WARNED YOU.
