<p align="center">
  <img src="assets/icon.png" alt="neha-captcha icon" width="128" height="128">
</p>

<h1 align="center">neha-captcha</h1>

<p align="center">
  A tray app that notices a verification dialog on screen, sounds an alert, and shows a live<br>
  picture in a small always-on-top panel so you can return to the game and solve it.
</p>

<p align="center">
  <img alt="Windows 10/11" src="https://img.shields.io/badge/Windows-10%20%2F%2011-0078D6?logo=windows&logoColor=white">
  <img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white">
  <img alt="Installer and portable exe" src="https://img.shields.io/badge/ships%20as-installer%20%2B%20portable%20exe-8b7bff">
</p>



---

## Table of contents

- [What it is](#what-it-is)
- [Features](#features)
- [How it works](#how-it-works)
- [Quick start](#quick-start)
- [The panel](#the-panel)
- [Pausing an external macro](#pausing-an-external-macro)
- [The interactive view](#the-interactive-view)
- [The mobile companion](#the-mobile-companion)
- [Trying it without the real dialog](#trying-it-without-the-real-dialog)
- [Relay modes](#relay-modes)
- [Settings](#settings)
- [Configuration](#configuration)
- [Profiles](#profiles)
- [Updates](#updates)
- [Troubleshooting](#troubleshooting)
- [Limits](#limits)
- [Where the data lives](#where-the-data-lives)
- [Project layout](#project-layout)
- [Development](#development)
- [Releasing](#releasing)

## What it is

A verification dialog can open in one window while you are busy in another, and its timer runs
out before you see it. **neha-captcha** watches the screen for dialogs it has a *profile* for.
When one appears it plays a sound and shows a panel in the top-right corner with a live picture
of the dialog. Choose **Go to window**, read the captcha and solve it in the game. The desktop
panel never types or clicks in another program.

You always solve the captcha yourself. The app never reads, recognises or guesses the text: there
is no OCR, no model and no solving service in it. It notifies and relays, nothing else.

Shipped as `neha-captcha-setup.exe` (installer) and `neha-captcha-<version>.exe` (portable), with
the separate VIIPER server embedded and started only for virtual HID input. Windows only.

## Features

- **Detection at any size.** A small anchor image of the dialog is matched at scales from 0.5x to
  2.5x, on every monitor.
- **Low idle cost.** A few scales are checked per tick in rotation; once the dialog's scale is
  known a check takes a few milliseconds.
- **A panel that stays out of the way.** Borderless, always on top, shown without taking keyboard
  focus. A global hotkey brings the captcha window forward.
- **Live picture.** The crop refreshes every tick, so the timer, the remaining chances and a
  refreshed captcha image stay current.
- **Phone companion.** Pair an iPhone or Android phone by QR code to receive captcha pictures and
  alerts. The optional interaction switch also enables the local browser stream; it is off by
  default, and the desktop panel always remains the primary interface.
- **No injected desktop input.** The panel shows the captcha and brings its window forward; you
  solve it directly in the game.
- **Leaves your machine as it found it.** The clipboard (text, images, file lists), the pointer
  position and the focused window are put back after a relay.
- **Refuses rather than misfires.** Nothing is clicked or typed unless the dialog's own window is
  in front at the input point and the dialog was seen on the latest check.
- **Profiles are data.** Add a dialog by dropping a folder next to the exe; no rebuild.
- **Installer and updates.** Start-menu shortcut, uninstaller and one-click updates for installed copies;
  the portable exe keeps update notifications without installing anything.

## How it works

```
 screen / one window ──► watcher ──► events ──► controller ──► panel + sound
   (mss / PrintWindow)   template     appeared    (Tk thread)        │
                         matching     updated                        │ Go to window / hotkey
                                      missed                         ▼
                                      gone                       focus ──► the dialog
                                                                      (you solve it there)
```

1. Every `interval_ms` the watcher grabs each monitor (or one window) and looks for each
   profile's anchor in the middle of the frame.
2. Two matching ticks in a row make the dialog *present*; three misses in a row make it *gone*.
3. While present, the controller shows the panel, keeps its picture fresh and repeats the sound
   until you answer.
4. **Go to window** or the hotkey brings the dialog's window forward. You enter the answer there.

## Quick start

1. Download `neha-captcha-setup.exe` from the [latest release](https://github.com/Lukeabreu/neha-captcha/releases/latest)
   and run it. The installer uses `%LOCALAPPDATA%\Programs\Neha Captcha` by default, adds a Start
   Menu shortcut and offers an optional desktop shortcut. It also installs the signed usbip-win2
   driver; Windows asks for administrator rights for that step. Alternatively, put the portable
   `neha-captcha-<version>.exe` in a folder of its own and run it.
2. Start the app. An icon appears in the tray; a `config.toml` with every setting and its default is
   written on first start.
3. Run the program that shows the dialog in **windowed or borderless** mode.
4. When the dialog appears: choose **Go to window** in the panel and solve it in the game.

The first start is unsigned, so Windows SmartScreen may ask for confirmation.

The exe asks for administrator rights every time it starts, behind the Windows consent prompt.
Many games run as administrator, and Windows drops answers, clicks and keys sent to such a program
from an ordinary one. Run from source, it has only the rights it was started with, and the panel
or the phone says so when that is not enough.

Optional browser/phone interaction prefers a virtual USB keyboard and mouse. The setup includes
[usbip-win2 0.9.8.1](https://github.com/vadimgrn/usbip-win2/releases/tag/v.0.9.8.1), installing only
its client and signed drivers (no GUI, SDK or debug symbols), and bundles
[VIIPER 0.9.0](https://github.com/Alia5/VIIPER/releases/tag/v0.9.0), which the app starts on loopback
only. An existing USBip installation is reused instead of being upgraded automatically. The app
finds `usbip.exe` on `PATH`, in `Program Files\USBip` or in the installation folder recorded in the
Windows registry; no global `PATH` change is needed. Without the driver, it logs the reason
and keeps using its existing `SendInput` backend. The portable exe does not install drivers.

**USB devices on USB 3.0 hubs restart briefly while usbip-win2 is being installed.** Finish critical
file transfers, calls or recordings first. Uninstalling Neha Captcha does not remove the shared USBip
driver; remove **USBip** separately in Windows Settings if it is no longer needed.

## The panel

| Element | What it does |
| --- | --- |
| Picture | Live crop of the dialog, refreshed every check |
| **GO TO WINDOW** | Brings the original dialog forward so you can solve it there |
| **PAUSE / RESUME MACRO** | Sends the configured standard key or combo; shown only when configured |
| **✕** / **Esc** | Hides the panel until the dialog next appears |
| `ctrl+alt+c` | Global hotkey: brings the original dialog forward |
| Orange line | Why a relay did not happen |
| Footer | Running version, and a link when a newer one exists |

The tray icon has **Settings**, **Pause / Resume**, **Open config**, **Open log** and **Quit**.
**Open interactive view** also appears when the optional stream is enabled. Double-clicking the
icon opens Settings.

## Pausing an external macro

Click **Macro › Pause/resume key**, then press the key, combo or mouse button that toggles your
external macro, such as `f13`, `scrolllock`, `ctrl+alt+g` or `mouse4`. Escape cancels recording;
**Clear** hides the macro controls. The captcha panel then has a **Pause macro** / **Resume macro**
button, and so does the mobile app for every paired phone. The phone's button works whether or not
**Allow answers** is on: it can only press this one hotkey. Pause the macro before entering the
captcha and resume it after the dialog is solved.

The button sends the hotkey, held for a twentieth of a second, and changes its label only after a
successful send. It cannot read the macro tool's actual state, so check that the macro stopped
before typing; pressing the real key yourself leaves the label one step behind. A failed send
leaves the label unchanged and shows an error.

The hotkey is sent through the virtual HID keyboard and mouse when VIIPER is available, or simulated
through Windows otherwise. A tool that listens for Windows input (AutoHotkey and similar) sees it. Macros
that run from a hardware key of the device itself, as iCUE and G HUB assignments do, are started
and stopped by that physical key and may not react to either path: try the button with your tool
before relying on it. A script that polls a lock key, such as a G HUB Lua script checking Scroll
Lock, can be paused with `scrolllock`.

Proprietary Corsair **G** keys, including G2, are not standard Windows keys and cannot be emitted
directly by this feature. Configure the macro tool to toggle on a standard key or combo instead.
This does not stop a hardware macro already running inside the keyboard unless that tool accepts
the configured toggle.

## The interactive view

Interaction is **off by default**. To enable it, open tray icon › **Settings**, turn on
**Phone › Allow answers**, and save. Then choose **Open interactive view** in the tray. The desktop
panel remains visible and primary whether this switch is on or off.

Do not open `web/index.html` directly: it is the client, not the server, and only connects through
the `http://127.0.0.1:...` address provided by the running app.

The optional page can click or drag on the original dialog and send an answer through the relay.
With usbip-win2 installed, keys, mouse buttons and relative drag motion go through VIIPER's virtual
USB devices; otherwise they use synthetic Windows input. The desktop panel does not use either.

Frames are JPEG images and commands are JSON messages over a WebSocket. Coordinates are relative
to the pictured dialog and carry a frame ID. A new frame goes out on every screen check, so an
interaction usually names one that is a check or two old; it is relayed as long as the dialog is
still where that frame showed it, and refused if the dialog has moved since or the frame belongs
to an earlier appearance. A missed check also blocks input until the dialog is found again. Clicks
and drags retain the foreground-window, covered-window and elevation checks. From the local page
they restore the pointer and previous focus afterwards; from a phone they leave both in the
dialog's window, since whoever is on the phone is not using this PC.

A click holds the button briefly before releasing it, and a drag is replayed at the pace it was
made (each point may carry `t`, milliseconds since the press; a drag longer than three seconds is
compressed to three). Without that pacing a game reads the whole gesture as a single instant.

The local server listens only on `127.0.0.1`, on a random available port. It is not exposed to the
LAN or internet. In `relay = "focus"` mode the page is read-only. If it cannot start, the desktop
panel continues to work normally.

## The mobile companion

The [neha-captcha-mobile](https://github.com/Lukeabreu/neha-captcha-mobile) app supports iOS and
Android. To pair a phone:

1. Open tray icon › **Settings › Pair phone**. The desktop shows a QR code valid for five minutes.
2. In the mobile app, choose **Pair a PC**, scan the code and confirm the PC name.
3. Keep the phone and PC on the same trusted local network. Windows Firewall may ask you to allow
   neha-captcha; the mobile service uses port 8765 or an available ephemeral port shown in the QR.

The phone receives the captcha image and a two-minute countdown even when **Allow answers** is off.
In that default mode it tells you to open the game on your PC and offers no remote input. With the
switch on, tap, drag and typing commands use the same frame and window protections as the local
WebSocket view. Turning the switch off also invalidates mobile commands already waiting in the
desktop queue.

The phone types live: what you type on its keyboard is entered in the dialog's window key by key,
through the `typing` setting, with no separate answer to send. Opening the phone keyboard clicks
the profile's answer field first, and the app's **Confirm** button clicks the profile's confirm
point. The picture is the whole dialog, so a tap on its own Confirm button does the same. Only text and the Backspace, Enter, Tab and Esc keys are accepted,
one at a time and only while a captcha is on screen: there are no modifiers or shortcuts, so a
paired phone cannot drive the rest of the PC.

While a captcha is on screen and a phone is connected, the phone gets a live picture: the dialog's
own rectangle is read again `stream_fps` times a second (12 by default, at most 30) and sent when
it changed, so a click or a key is seen as it lands. Nothing but that rectangle is read or sent,
and the dialog is still looked for only once per `interval_ms`. `stream_fps = 0` goes back to one
picture per check.

A screen capture leaves the mouse pointer out, so with the switch on each picture also says where
the PC's pointer is over the dialog (`pointer`, as fractions of it; absent when it is elsewhere),
and the app draws it there.

Pairing uses a short-lived QR credential followed by a per-device auth token. The desktop stores
only auth-token hashes, plus each phone's alert topic when it has remote alerts on, in the
owner-only `paired_devices.json`. Tokens, QR payloads and answers are never logged. The WebSocket is plaintext
transport intended for a trusted LAN, not the internet.

The running app can always show local notifications driven by its WebSocket. Remote alerts also
reach a phone whose app is closed, on iOS and Android, through [ntfy](https://ntfy.sh): no account,
no Apple developer membership and no Firebase project are involved.

1. Install the ntfy app on the phone.
2. On the PC, turn on **Settings › Phone › Remote alerts**.
3. In the mobile app, open the paired PC, turn on **Alerts while the app is closed** and follow the
   button that subscribes the ntfy app to this phone's topic.

Each paired phone has its own random topic, made by this PC when the phone turns alerts on and
handed to it over the paired connection. Turning alerts off on the phone, or pairing it again,
makes the PC forget the topic. The PC publishes one message per new captcha to each registered
phone, not for image updates or dismissal. The message holds a fixed text and the PC's name, never
the captcha image or answer. Anyone who learns a topic could read those alerts, so it is kept only
in the owner-only pairing file and never logged.

**ntfy server** is `https://ntfy.sh` unless you change it. The public server allows 250 messages
a day from one network address; a captcha sends one message per registered phone. A server of your
own lifts that limit and works for Android, but an iPhone only receives instantly through ntfy.sh,
so a self-hosted server must still forward to it. The alert needs internet on both sides, while
pairing, pictures and answers still use the LAN connection.

Both presentation options retain the capture limits: a minimised window, an unavailable monitor
and a hidden dialog in `capture = "screen"` mode still cannot provide a picture.

## Trying it without the real dialog

Detection works on whatever is on screen, so a picture or a video of the dialog is enough to see
the alert and the panel. To try the complete desktop flow, use the test page:

1. Start the exe.
2. Save [`tools/test-dialog.html`](tools/test-dialog.html) and open it in a browser, maximised.
   It shows the reference dialog with a real text field and a real Confirm button where the
   profile expects them.
3. Within a few seconds the alert plays and the panel appears. Choose **Go to window**, type the
   answer directly in the test page and click its Confirm button. The bottom bar reads
   `received #1 (confirm click): "..."`.

To test the optional WebSocket relay, enable **Allow answers** in Settings and choose **Open
interactive view** in the tray. The game or another target may reject either virtual or injected
input.

On the page, **Size** redraws the dialog at another scale, **Hide** makes the panel go away
after about a second and a half, and **Hide now, show in 8 s** gives you time to switch to
another window first. With `capture = "screen"` the page has to stay visible (a second monitor,
or side by side); to test with the browser covered, set `capture = "window"` and
`window_title = "neha-captcha test dialog"`.

[`tools/test-game.html`](tools/test-game.html) is the same test over a screenshot of the game:
the dialog sits in the middle of the scene at the size of the browser window, with a real field
and a real Confirm button over the painted ones. Its bottom bar also names every click (and
where it landed), every drag and the last keys pressed, which shows what a phone's taps and
live typing did. Its window title is `neha-captcha test: dialog over the game`.

`scripts/make_test_page.py` regenerates both pages.

## Relay modes

These modes apply only to the optional WebSocket view. Set them with `relay` in `config.toml`.
The desktop panel always uses **Go to window** and never sends an answer.

| Mode | What is sent to the other program | Use it when |
| --- | --- | --- |
| `paste` (default) | A click, Ctrl+A, Ctrl+V, then the submit action | The dialog's field accepts paste |
| `type` | A click, Ctrl+A, the answer key by key, then the submit action | Paste is not accepted |
| `focus` | Nothing. The window is brought to the front and you type there | Synthetic input is unwanted or ignored |

With VIIPER available, ordinary ASCII keys, shortcuts, mouse buttons and relative mouse motion are
HID reports from virtual USB devices. Absolute pointer positioning uses `SetCursorPos`; Unicode
characters outside the HID keyboard map still use `SendInput`. Without VIIPER, `paste` and `type`
use `SendInput` as before. The log names the selected backend. `focus` makes the optional web view
read-only.

After the answer is entered, `submit` decides what happens: `click` (the dialog's confirm
button), `enter`, or `none`.

## Settings

<p align="center">
  <img src="docs/settings.png" alt="The settings window" width="1000">
</p>

Tray icon › **Settings** (or a double-click on the icon) opens a native Go + Wails v3 window from
a helper embedded in the same `neha-captcha.exe`, without opening a browser. Both installed and portable
builds remain a single file. The interface is HTML/CSS served only on localhost with a fresh private address.
The sidebar organises General, Detection, Phone, Input,
Updates, Logs and About; Logs can also copy or open the real desktop log. **Save changes** checks the
values, writes `config.toml` and applies them at once:
the panel, watcher and hotkey are rebuilt without restarting the app. An unacceptable value is named
in the notice bar and nothing is saved until it is fixed.

## Configuration

The same settings live in `config.toml`, next to the exe. If you edit the file by hand, restart
the app (tray › Quit, then run it again). A wrong value falls back to its default and is
reported in the log; it never stops the app. Saving from the Settings window rewrites the file
with its explanations, so hand-written comments in it are not kept.

| Key | Default | Meaning |
| --- | --- | --- |
| `interval_ms` | `500` | Time between checks |
| `capture` | `"screen"` | `"screen"`: every monitor, sees only what is visible. `"window"`: one window, also while covered |
| `window_title` | `""` | For `capture = "window"`: part of the window's title |
| `search` | `"center"` | `"center"`: middle 60% of each frame. `"full"`: all of it |
| `profiles` | `[]` | Profiles to watch; empty means all |
| `relay` | `"paste"` | `"paste"`, `"type"` or `"focus"` |
| `submit` | `"click"` | `"click"`, `"enter"` or `"none"` |
| `typing` | `"scancode"` | For `relay = "type"`: `"scancode"` (US key positions) or `"unicode"` |
| `key_delay_ms` | `30` | Pause between each click and key |
| `paste_settle_ms` | `100` | For `paste`: wait before the clipboard is put back |
| `hotkey` | `"ctrl+alt+c"` | Global hotkey to bring the captcha window forward |
| `macro_hotkey` | `""` | Standard key, mouse button or combo pressed by the macro pause/resume button on the panel and on paired phones |
| `interactive_view` | `false` | Allow answers/clicks/drags from localhost and clicks/drags/live typing from paired phones; phone images/alerts work either way |
| `stream_fps` | `12` | Pictures of the captcha sent to a connected phone each second (at most 30); `0` sends one per check |
| `push_enabled` | `false` | Alert paired phones through ntfy when a captcha appears, also while the phone app is closed |
| `push_server` | `"https://ntfy.sh"` | The ntfy server alerts are published to; the ntfy app on the phone must use the same one |
| `sound_file` | `""` | A `.wav` to use instead of the built-in alert |
| `sound_repeat_s` | `10` | Seconds between repeats while unanswered; `0` plays once |
| `update_check` | `true` | Look for newer releases |
| `update_repo` | `"Lukeabreu/neha-captcha"` | Where releases are published |
| `github_token` | `""` | Only for a private `update_repo` |
| `debug` | `false` | Log the match score every check and save the last frame to `debug/` |

## Profiles

A profile is a folder describing one dialog:

```
profiles/
  daeva/
    anchor.png      a crop of a part of the dialog that never changes
    profile.toml    where things are, relative to the anchor
    reference.png   the screenshot the numbers were measured from (optional)
```

```toml
# profile.toml — pixels in the reference screenshot, measured from the anchor's top-left
threshold = 0.85              # match score needed, 0..1
dialog = [-45, -4, 250, 270]  # x, y, width, height of the area shown in the panel and on a phone
input = [55, 149]             # point to click to focus the text field
confirm = [80, 244]           # point to click to submit
```

The `daeva` profile is built in. To add or override one, create a `profiles` folder **next to
the exe** with the same layout; a folder there replaces the built-in profile of the same name.

Making a profile:

1. Take a screenshot of the dialog at the size you normally see it.
2. Crop a distinctive, unchanging part (a title, a fixed line of text) to `anchor.png`. Avoid
   anything that changes: the captcha image, timers, counters.
3. Measure the three positions from the anchor's top-left corner and write `profile.toml`.
4. Start the app with `debug = true` and open `debug/<name>.png`: the anchor is outlined in
   green and the dialog area in yellow, with the score.

## Updates

Twenty seconds after it starts, and every six hours, the app asks GitHub for the newest release
of `update_repo`. When there is a newer one, a tray notification appears, the tray menu gains a
**Get vX.Y.Z** item and the panel footer shows an update link.

In a copy installed by `neha-captcha-setup.exe`, choosing that update downloads the new setup from
the same GitHub release, runs it silently, closes the old app and lets the installer reopen the new
version. Nothing changes until you choose the update. The installer preserves `config.toml`, logs,
paired phones and custom profiles. The portable exe and private repositories open the release page
instead, so you can review and download the files yourself.

The same flow is in **Settings › Updates**: **Check for update** makes an immediate check, even when
periodic checks are off, and shows the current version, the result and release links. An installed
copy shows **Install update**; a portable copy shows **Open release**. The **Check for updates** switch
controls the automatic 20-second/six-hour checks.

For a public repository no token is needed, and the check does not touch GitHub's REST API (which
allows only 60 anonymous requests an hour per IP address and fails on shared networks): the
version comes from the redirect of `github.com/<repo>/releases/latest`.

Releases of a **private** repository need a token, and are then read through the API. Create a
fine-grained GitHub token with read-only *Contents* access to the repository and put it in
`config.toml`:

```toml
github_token = "github_pat_..."
```

or set the `NEHA_CAPTCHA_GITHUB_TOKEN` environment variable. Set `update_check = false` to turn
the check off.

## Troubleshooting

**The dialog is on screen and nothing happens.** Set `debug = true`, restart, and look at the
log: each check prints `score` and scale. A score well below `0.85` means the anchor does not
look like your dialog (different language, UI skin or rendering); make your own `anchor.png`
from a screenshot of your screen and put the profile next to the exe. If the dialog sits near a
screen edge, set `search = "full"`.

**It stops detecting when the monitor is switched to another input, turned off or unplugged.**
Windows treats many monitors (DisplayPort ones in particular) as unplugged when they switch
input or power down, and replaces the desktop with a small stand-in. The log records this: look
for `capturing ...` lines, which are written whenever the captured area changes, for example
from `2560x1440 at 0,0` to `1024x768 at 0,0`. A window on the lost monitor is moved to another
one, often at another scale; every scale is tried for the two checks after the captured layout
changes, and the last two scales a dialog was seen at are tried on every check, so it is found
again at once. Windows can also hold a screen
read for seconds, or for good, while a monitor is away. A read that does not come back within
three seconds is given up on (`capture failed: capture did not return within 3 s`), the screen
grabber is replaced (`capture has not returned, replacing the screen grabber`) and the app keeps
checking; `capture is working again` marks the recovery. If every replacement hangs too, nothing
can be detected until the monitor is back, and the log shows it. Things to try, one at a time:
`capture = "window"` with `window_title`, which does not depend on the desktop's size; a monitor
option that keeps the DisplayPort link alive while on another input (often called *DP hot-plug
detection* or *deep sleep*); or an HDMI connection or a display emulator plug. With
`debug = true`, `debug/<profile>.png` shows exactly what was captured, and every time a dialog
stops being found a picture of each captured area at that moment is kept as
`debug/lost-<date>-<time>-...jpg` (the last five times).

**It only works while the window is visible.** That is `capture = "screen"`. Set
`capture = "window"` and `window_title` to part of the window's title to watch it while covered.
A minimised window cannot be captured.

**The panel says "could not focus the window".** Windows refused to bring the other window
forward, or something still covers the dialog's text field. Nothing was typed.

**The panel or the phone says "run neha-captcha as administrator".** The other program is elevated
and this one is not. The released exe always starts elevated; this appears with an older exe or
when running from source.

**The panel says "the dialog is not on screen right now".** The dialog was not found on the
latest check, so nothing was sent. If it is still there, press Enter again.

**The old clipboard content was pasted instead of the answer.** The other program reads the
clipboard slowly; raise `paste_settle_ms`.

**The answer comes out in the wrong case or with wrong symbols in `type` mode.** `scancode`
typing assumes a US key layout; use `typing = "unicode"`.

**No tray icon, nothing in the log.** Another copy is already running (only one is allowed).

**The tray icon vanishes after a monitor is switched, unplugged or turned off.** Windows rebuilds
the taskbar then and can drop icons. The app checks every five seconds and puts its icon back;
the log says `tray icon was gone and has been put back` when that happened. On Windows 11 a
restored icon may land in the hidden-icons overflow (the `^` next to the clock).

**The panel does not appear over the other program.** Exclusive fullscreen hides every other
window; use borderless or windowed mode.

## Limits

- Windows 10/11, 64-bit only.
- Exclusive-fullscreen programs cannot show the panel on top and cannot be captured in `window`
  mode.
- A program may reject virtual USB devices or synthetic input. It may ignore or act on the optional
  web `paste`, `type`, click and drag relays and on a phone's live typing. The desktop panel sends
  no input itself.
- `window` capture assumes the target is DPI aware.
- The exe is not code signed.

## Where the data lives

The app writes these files next to the exe:

| File | What |
| --- | --- |
| `config.toml` | Settings |
| `neha-captcha.log` | Detection and relay events, rotated at 1 MB (the typed answer is never logged) |
| `neha-captcha-crash.log` | Written only if the app dies inside native code; empty otherwise |
| `settings-window-error.log` | Output from the native Wails settings window if it cannot start |
| `paired_devices.json` | Stable PC ID, SHA-256 hashes of auth tokens, and each phone's alert topic; owner-only file, never logged |
| `profiles/` | Your own profiles (optional) |
| `debug/` | Last frame per profile and pictures of the screen from the last five times a dialog was lost, only with `debug = true` |
| `installed.flag` | Written by the installer to enable one-click updates; portable exes do not have it |

## Project layout

```
src/neha_captcha/
  app.py          wiring: threads, tray, self-check
  config.py       config.toml
  profiles.py     profile loading and geometry
  detect.py       multi-scale template matching, presence debounce
  capture.py      screen and window sources
  watcher.py      one tick: grab, match, emit events
  controller.py   events and panel actions -> sound, panel, relay
  relay.py        answer, click and drag relay sequences
  web.py          localhost HTTP/WebSocket server
  mobile.py       authenticated LAN phone pairing and captcha delivery
  push.py         asynchronous metadata-only ntfy alerts
  pairing.py      the QR pairing window
  panel.py        the visual Tk panel and Go to window button
  settings.py     localhost settings API and Wails shell launcher
  theme.py        colours and type
  update.py       release check and installer download
  keys.py         scan codes, hotkey parsing
  viiper.py       virtual USB HID input and the local VIIPER server
  win32/          SendInput, windows, clipboard, hotkey, sound (ctypes only)
profiles/daeva/   the built-in profile
web/index.html    browser client for the interactive view
web/settings.*    HTML/CSS/JS for the desktop settings window
wails-settings/   Go + Wails v3 settings shell embedded in the main exe
installer/        Inno Setup script and installed-copy marker
tests/            pytest; tests/test_win32.py runs only on Windows
```

Everything outside `win32/` runs on macOS and Linux too, which is where most of the tests run
during development. The Windows-only tests drive a real text field with real input in CI.

## Development

```sh
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt     # Windows: .venv\Scripts\pip
.venv/bin/python -m pytest -q
.venv/bin/python scripts/preview_panel.py panel.png   # render the panel to a picture
```

Starting the exe with `--check-update` runs one update check and writes the outcome to the log.

`python run.py` starts the app (Windows). `python run.py --selfcheck` loads the config and
profiles, captures one frame, runs detection, builds the panel and the tray icon, then exits
with 0 or 1; CI runs it against the built exe.

## Releasing

1. Set the version in `pyproject.toml` and `src/neha_captcha/__init__.py`.
2. Merge to `main`, then tag: `git tag -a v0.2.0 -m "neha-captcha v0.2.0" && git push origin v0.2.0`.
3. The **build** workflow tests on `windows-latest`, downloads VIIPER and usbip-win2 with pinned
   SHA-256 checksums, builds the exe with PyInstaller and the setup with Inno Setup, installs the
   signed USBip driver, self-checks both the portable and installed exes, tests uninstalling, and
   attaches both setup and portable exe to a GitHub Release for the tag. A tag that does not match
   the version in the code fails the build.
