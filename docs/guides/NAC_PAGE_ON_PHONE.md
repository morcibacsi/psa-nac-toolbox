# The NAC page on your phone

The NAC settings page (the **NAC** button in the bridge app) also opens in a
phone's browser. You get the same page as on the NAC's screen, with the same
settings. This works when the NAC is connected to the bridge's Wi-Fi.

## Setting it up once

1. **Switch it on.** On the NAC's screen, open the NAC page, select
   **App service**, switch on **Phone and PC access** and tap **Apply**.
   It's off by default.
2. **Connect the phone** to the bridge's Wi-Fi.
3. **Open `http://<bridge>/nac`** in the phone's browser. On the bridge's own
   network that is `http://192.168.100.1/nac`. **Bookmark this address**, not
   the one the browser shows afterwards: the bridge forwards you to the NAC's
   current address, which can change.

**Or scan the QR code.** When the phone is on the same Wi-Fi as the NAC, the
NAC page's **App service** view shows a QR code under **Phone and PC access**
(once it is switched on and applied). Scan it with the phone's camera to open
the page at the NAC's current address, `http://<NAC>:18303/`. That address can
change, so bookmark `http://<bridge>/nac` instead.

If Android asks whether to stay connected to a network without internet,
answer **Stay connected**. Otherwise the phone may try the page over mobile
data and not find it.

## During wireless Android Auto

The phone is then on the NAC's own hotspot, and the page is at
`http://172.31.254.1:18303/`. The bridge isn't needed for this, but
**Phone and PC access** has to be on.

An ordinary browser on the phone may not find it: Android keeps that Wi-Fi for
Android Auto and sends other apps over mobile data. It needs an app that asks
Android for the hotspot's network itself.

## Downloading the logs

On the phone, **Logs** has a **Download logs** button above "Copy logs to USB".
It saves one ZIP file, `nac-logs_<date>_<time>.zip`, with the same files as a
copy to a USB drive (see "Copying the logs to a USB drive" in the
[USB guide](USB_UPDATES.md)). It isn't compressed, so it can take a while over
Wi-Fi. Most logs are lost when the NAC restarts, so download them before that.

Private data is taken out unless you switch on **Include private data** first;
that download is named `nac-logs_<date>_<time>-PRIVATE.zip`. What is removed
and what stays is in the same part of the USB guide.

The NAC collects and filters the files first, which can take a few minutes, so
the download grows only after a while. The page shows how far it is, and the button works again when the download
has ended.

## Installing an update from the phone

**The newest release.** On the phone, **USB updates** shows the newest NAC release.
Tap **Install**: the phone downloads it from GitHub, checks it and sends it to the
NAC. The phone needs internet for this. If it has none on the bridge's Wi-Fi:

1. Keep the page open, switch the phone to mobile data and tap **Install** (or
   **Try again**, if the release isn't shown yet). The page downloads the release
   and says that the NAC doesn't answer.
2. Connect the phone to the bridge's Wi-Fi again and tap **Install**. The page
   still has the file and sends it.

Pre-releases aren't offered here.

**A file of your own.** Below that is **Install an update from this device**. Tap
**Choose file** and pick the file as you would put it on a USB stick:

- a NAC release, `nac-release-<version>.tar.gz`
- an app update, `nac-update-<app>-<version>.tar.gz`
- a speed limit map, `nac-speedmap-<region>-<date>.dat`

Either way the phone sends it to the NAC, and the USB updater installs it within a few
seconds. The page shows how it goes and then the updater's result, which also
goes to the update log. The NAC's screen shows the progress as well. In that log it shows as "NAC manager package update",
the same as an update from the PC manager.

- A release or app update older than what is installed asks first.
- If the phone added something like " (1)" to the name of a downloaded file,
  rename it back first: the page refuses other names.
- An app being updated stops for a moment. When the App service itself is
  updated, the page waits for it to start again.

## What you see

- **The NAC page.** The bridge forwards the phone to `http://<NAC>:18303/`,
  where the App service serves the page.
- **"Waiting for the NAC..."** The bridge hasn't heard from the NAC yet. The
  App service connects to the bridge about a minute after the NAC starts, soon
  after the NAC joins the bridge's Wi-Fi again, and every 5 minutes. The page
  tries again by itself every 5 seconds.
  If the NAC's start page is the NAC page itself (not the bridge's app), this
  works only on the bridge's own Wi-Fi, not when the bridge and the NAC are both
  on another network.
- **"Phone access to the NAC page is off".** Switch it on as in step 1.

## Requirements

- The App service from this release or later, and a bridge firmware with
  `/nac` (PSA VAN-CAN bridge, December 2026 or later).
- The NAC connected to the bridge's Wi-Fi as a client, or the phone on the NAC's
  own hotspot (see "During wireless Android Auto").

## Security

There is no extra password. Anyone connected to the bridge's Wi-Fi or to the
NAC's hotspot can open the page, change the settings and install updates while
phone access is on. The two Wi-Fi passwords protect it, so keep them private.
Switch phone access off when you don't need it.
