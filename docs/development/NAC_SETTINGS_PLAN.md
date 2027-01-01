# The NAC settings page, on the NAC's own screen

The settings of the apps we put on the NAC (Swipe volume, the App service, the Android Auto apps and
the rest), changed on the NAC's own screen, without SSH, the manager or a PC. [USB_UPDATE_PLAN.md](USB_UPDATE_PLAN.md)
installs the apps; this page sets them up and shows what the updater installed. The page is part of the
bridge's web app world (Connected Apps): see [WEBAPP_ROADMAP.md](WEBAPP_ROADMAP.md) for the App service
and the loader it rides on.

## What the user does

1. Open Connected Apps. On the bridge web app's Home, tap **NAC** (a header button, next to "Reload app").
   It shows only when the NAC has the App service with this page.
2. The page opens over the web app: the installed apps with their versions and whether they run, each
   app's settings as switches, sliders and choices. A change takes effect at once.
3. **Back** leaves the web app exactly as it was.

It also opens on a phone, and on its own from the NAC's browser (below).

## The page: `nac/webapp/`

A Preact SPA that belongs to the NAC, not to the bridge's web app. The web app gets only a button and a
few lines that open the page; the page changes with the NAC's apps and nac-appserver's API.

- **Built like the bridge's app:** Preact 10, webpack, Babel with ES5 settings, terser `ecma: 5`,
  `ascii_only`. One file, `dist/nac-page.js`, with its CSS inside. `check-page.cjs` runs the bridge's
  bundle checks plus two: the text `</script` must not appear (the page is written into an iframe inside
  a `<script>`), and a 128 KiB size limit.
- **The same look:** copies of the bridge app's `components/ui.jsx`, `Scroller.jsx`, `theme.js` and the
  base styles live in `nac/webapp/src/shared/`, each marked with the bridge commit it came from. Copies,
  not imports, so this repo builds without a bridge checkout; `npm run check-shared` compares them with
  a checkout when one is given.
- **The theme:** an iframe gets none of the native objects (`Device`, `HMI`, `System`, `Car`:
  [NAC_BROWSER.md](../research/NAC_BROWSER.md)), so the web app passes its palette in the `nac-open`
  message and again on each ambience change (`nac-theme`). Without one, the page uses the default blue.
- **Requests:** a copy of `socketBridge.js` pointed at `ws://127.0.0.1:18300`; the same
  `{method, path, data}` → `{ok, data}`/`{ok, error}` requests, to nac-appserver only.
- **Layout:** the app area measures 1280×720 (not the documented 1280×620). The browser's own back arrow
  and menu sit over the bottom-left corner (about x 15-160, y 620-700), which the page keeps clear. The
  shared `Frame`'s top bar holds Back; apps on the left, the chosen app's settings on the right; no text
  fields (the virtual keyboard takes the whole screen), only switches, segments, choices and steppers.
- **On the NAC** the page is a file of its own, `share/appserver/nac-page.js`, next to `bin/nac-appserver`.
  nac-appserver reads it from disk when asked, so a new page needs no new program. A stick or the manager
  installs both together, and the page checks the API version (`nacpage.json`) before drawing controls.
- **Built and packed:** `npm run build` writes the page and its source hash; `tools/make_usb_update.py`
  refuses a page that is missing or older than its sources (`tools/nac_page.py`, `dist/nac-page.json`).
  Commit `nac/webapp/dist/` after each page change.

It is deliberately **not** an `http://` page: that would need an HTTP server, would carry a real origin
(refused), and would get the browser's `System.*` objects. The page stays in the web app's `null`-origin
world.

### Opening it and going back

The bridge's web app (bridge repo, one small change) opens the page and the page closes itself:

1. **Is there a page?** When Home opens, ask nac-appserver `GET nacpage.json`. No answer or an error →
   no button (a stock NAC, or an older service). An answer,
   `{"ok":true,"data":{"title":"NAC","api":1,"size":...,"id":...}}`, shows the button. `id` is the first
   32 hex digits of the page file's SHA-256, like a bundle's `bundleId`. nac-appserver answers this
   itself, so the button stays when the bridge is offline.
2. **Open:** fetch the page the way the loader fetches the app bundle — a `?nacpage=1` socket,
   `chunks-v1` metadata, then text messages of at most 8192 bytes, resume by `offset` and `bundleId`.
   Create a full-screen `<iframe>`, write into it the viewport meta tag and the page in a `<script>`
   (`contentDocument.open/write/close`; a page containing `</script` is refused). Post
   `{"type":"nac-open","theme":<palette>}`, and `{"type":"nac-theme","theme":<palette>}` on each ambience
   change. The iframe keeps the `null` origin, so its requests are accepted like the app's.
3. **Back:** the page posts `parent.postMessage("nac-close", "*")` and the app removes the iframe; the
   app was never unloaded. With no parent (opened another way), Back does `location.reload()`.

While the page is open the web app renders only the iframe, so only one Preact app is live. The page
talks only to nac-appserver; the bridge side is about 60 lines, versioned by `api`.

### On a phone, and on its own

- **On a phone:** the same page over the bridge's Wi-Fi, once phone access is on
  ([NAC_PAGE_ON_PHONE.md](../guides/NAC_PAGE_ON_PHONE.md)).
- **On its own:** `share/appserver/nac-page.html`, installed with the App service, is a small loader. It
  fetches the page over `?nacpage=1` and writes it into a full-screen iframe; Back (`nac-close`) does
  `history.back()`. Open it with Tasks → Browser: open a URL, preset "NAC settings page", which is
  `file:///Data/mnt-wt/custom/share/appserver/nac-page.html`. This page runs in the `file:` origin, so
  nac-appserver accepts `Origin: file://` as well as `null`. A `file:` page already reads any file and
  calls `System.*`, so this opens nothing new, and `file:` pages come only from the NAC's own disk or a
  stick set as the start page. All `file:` pages share one localStorage with the stock portal, so the
  page never clears it.

## Settings described by the apps

Each app ships a description of its settings in `share/<app>/settings` (Swipe volume's, shortened):

```
# Swipe volume: the settings the NAC settings page shows and may change.
title=Swipe volume
file=etc/topswipe.conf
apply=hup /tmp/nac-topswipe.pid
# KEY        TYPE  RANGE      DEFAULT  LABEL
ENABLED      bool  -          1        "Swipe volume on"
AXIS         enum  x|y        x        "Drag direction (x: left and right, y: up and down)"
ZONE_Y1      int   1..720     85       "Swipe area: bottom edge (pixels)"
STEP_PX      int   5..1000    80       "Movement per volume step (pixels)"
```

- `#` lines are comments. `name=value` lines describe the app: `title` (shown on the page), `file` (the
  settings file, relative to `/Data/mnt-wt/custom`) and `apply` (below). Every other line is one setting:
  key, type, range, default and a label in double quotes, separated by spaces.
- **Types:** `bool` (0 or 1, range `-`), `int` (range `LO..HI`, inclusive) and `enum` (range `a|b|...`).
  The default is what the program uses when the key is missing. The ranges are the program's own.
- The page builds its controls from these, so a new app or setting needs no change to the page or to
  nac-appserver. The files are lines rather than JSON so nac-appserver can read them in C without a JSON
  parser; `settings.json` hands them to the page as JSON (sections with fields and options), so the
  bridge app's way of drawing a form carries over.
- **`apply=`** says what makes a change take effect:
  - `hup <pidfile>` — the program re-reads its config.
  - `restart <start.d script> [...]` — after a save nac-appserver runs the scripts again, in order, as
    the boot does: detached (`setsid sh`), output in `/tmp/nac-custom/<name>.log`, stdin `/dev/null`, the
    D-Bus address set (the scripts use `systemctl` and `dbus-send`). One thread runs them; a save during
    a run queues one more round, so rounds never overlap and the last value wins. The reply is
    `"applied":"restarting"`. At most four scripts, each `start.d/<name>.sh`.
  - `none` — read at the next start.
- **`share/<app>/clash`** (optional shell script): prints one line when something else on the NAC is in
  the app's way, for example a NAC UNCHAINED feature ([EXTERNAL_PATCHES_PLAN.md](EXTERNAL_PATCHES_PLAN.md)).
  nac-appserver runs it before it switches the app on (sets the first `bool` to 1); a line is the error
  shown, and nothing is written. While the app is on and the script still prints, `settings.json` carries
  a `CLASH` status row. The app's start script runs the same file and keeps the app off.
- **Where it goes:** `share/<app>/`, which updates like `bin/` — not `etc/`, whose files are the user's
  own settings and are kept across updates. The updater must know `share/` before the first package that
  uses it (an older one refuses it as "not a NAC update file").

The manager's own Tasks read the same descriptions, so the two can't drift apart; `tests/test_topswipe.py`
and `tests/test_aawifi.py` check each description against the manager's settings (and, for wireless, its
scripts).

## The API in nac-appserver

On the `?api=1` socket, like `media.json`, as `{method, path, data}` (`settings.h`):

- **`GET nacpage.json`** — `{"title":"NAC","api":1,"size":...,"id":...}` when `share/appserver/nac-page.js`
  exists, else an error.
- **`GET settings.json`** — for each app in `apps/`: name, version, whether its programs run
  (`/proc/<pid>/exe`, as the updater checks), and, with a description, each setting's type, range, label
  and current value, plus the last lines of `update.log`.
- **`POST settings.json`, `data: {"app","key","value"}`** — the key must be in the description and the
  value fit its type and range (else `{"ok":false,"error":...}`, nothing written); rewrite only that
  key's line in the `.conf` (comments kept, key appended if missing, temp file renamed); apply it; answer
  with the value now in the file.
- **`GET language.json`, `data: {"lang":"hu"}`** — that translation of the page,
  `share/appserver/lang-hu.json`. `LANGUAGE` in the App service's settings chooses it (`auto`: the NAC's).
- **`GET/POST logs.json`, `data: {"drive":...}`** — the USB drives, and copying the apps' logs to one in
  the background (formats and the lock shared with the updater: `logcopy.h`). The page sends only a
  drive's ID, never a path. Private data is filtered out unless `"private":"include"`
  (`GET /logs.zip?private=include` on a phone).

The three that write need a small strict JSON reader; the read-only handlers only look for substrings.

## Safety

- Any page in the NAC's browser can open `ws://127.0.0.1:18300`, as for the other requests. So a request
  can only set a described key to a value in its range: no paths, no free text, no commands.
- Settings that open the NAC up (the ELM327 websocket firewall port, Bluetooth PINs) are shown read-only
  and stay with the manager.
- No new port: the page is reached only from the NAC's own browser (or, with phone access on, over the
  bridge's Wi-Fi).

## Open points

- Whether the page should also offer "restart this app" and "remove this app" (remove is what
  `nac-remove-<app>.txt` does), with a confirmation on the screen.
