# neha-captcha: captcha notifier and typing relay (Windows)

Date: 2026-11-30
Status: approved 2026-11-30

## Intent

While another application is in use, a verification dialog can appear in a
game or app window and go unnoticed until its timer runs out. neha-captcha
watches the screen, and when the dialog appears it plays a sound and shows a
small always-on-top panel in the top-right corner with a live picture of the
dialog and a text field. The person reads the captcha, types the answer in
the panel, and the tool types that answer into the dialog for them.

The person always solves the captcha. The tool only notifies and relays.

## Goals

- Detect a known dialog anywhere on any monitor, at any UI scale.
- Alert with a sound and a panel that does not steal keyboard focus.
- Show a live crop of the dialog (captcha image, timer, remaining chances).
- Relay the typed answer into the dialog and submit it, then return focus
  and the mouse pointer to where they were.
- Ship as a single `neha-captcha.exe` attached to a GitHub Release, built by
  GitHub Actions.

## Non-goals

- macOS or Linux support.
- An installer, installing updates automatically, or code signing.

## Anti-goals

- No automatic solving. The tool never reads, recognises or guesses the
  captcha text (no OCR, no model, no solving service). The answer always
  comes from what the person typed.
- No gameplay automation of any kind beyond entering the typed answer.
- No measures to hide the tool or its input from other software. It uses
  documented Windows APIs as they are, and its synthetic input stays marked
  as injected by the OS.

## Constraints

- Windows 10/11 only, 64-bit.
- Commits in this repo carry no `Co-Authored-By` trailer.
- No ticket ids or narration in code comments.
- Developed on macOS: everything that is not a Win32 call must be testable
  there, and Win32 calls are isolated behind small modules.

## Approaches

1. **Python + OpenCV + tkinter, packaged with PyInstaller (chosen).**
   Screen capture (`mss`), multi-scale template matching (OpenCV), the panel
   (tkinter) and the profile logic all run on macOS too, so detection and the
   panel can be exercised during development. Win32 parts (`SendInput`,
   foreground window, hotkey, sound) go through `ctypes` with no extra
   dependency. Cost: a ~60 MB exe, slower start, occasional antivirus false
   positives on PyInstaller one-file builds.
2. **Go, Win32 through syscalls.** Small single exe and trivial
   cross-compilation, but the panel and capture are Win32-only code that
   cannot be run during development here, and template matching has to be
   written by hand. Higher risk of shipping something untested.
3. **Go with a webview panel.** Easier UI than raw Win32 but adds the WebView2
   runtime dependency and still leaves detection hand-written.

The owner left the language choice open ("whichever is easier"). Python is
the pick because most of it can be verified before it reaches Windows.

## How it works

### Profiles

A profile describes one dialog. `profiles/<name>/` holds:

- `anchor.png`: a crop of a part of the dialog that never changes (for the
  bundled `daeva` profile, the "Daeva Verification" title bar).
- `profile.toml`: rectangles and points expressed relative to the anchor's
  top-left, in reference-image pixels:
  - `dialog`: the area shown in the panel
  - `input`: the point to click to focus the dialog's text field
  - `confirm`: the point to click to submit
  - `threshold`: match score needed (default 0.85)
- `reference.png`: the full screenshot the numbers were measured from, kept
  for tests.

The bundled `daeva` profile is built from `profiles/daeva/reference.png`
(250x270). Profiles are embedded in the exe; a `profiles/` folder next to the
exe adds or overrides them, so new dialogs need no rebuild.

### Detection

Every `interval_ms` (default 500) the watcher grabs a frame and, for each
enabled profile, runs grayscale template matching of the anchor (both sides
lightly blurred, which keeps scores stable across scales). Scales run from
0.5x to 2.5x in steps of 0.1. A full sweep of a 4K monitor costs about 0.7 s,
too much to repeat every tick in the background, so each tick checks the
two most recent scales the dialog was seen at (a window moved to another
monitor is often drawn at another scale) plus three more in rotation: the whole range is covered
every 7 ticks (3.5 s at the default interval), and once a scale has matched,
a tick costs a few milliseconds. A match gives the anchor position and scale,
and every profile rectangle is mapped to screen coordinates from those.

The dialog always opens in the middle of the screen, so by default
(`search = "center"`) only the central 60% of each monitor (or of the captured
window) is searched, which is faster and leaves less room for false matches.
`search = "full"` searches everything.

The dialog counts as present after 2 consecutive matching frames and as gone
after 3 consecutive misses.

The panel shows a copy of the dialog, so its own area is blacked out of every
frame before matching.

Two capture sources, chosen in config:

- `screen` (default): the whole virtual desktop, all monitors. Sees only
  what is visible, so a dialog covered by another window is not detected.
- `window`: one window picked by a title substring, captured with
  `PrintWindow(PW_RENDERFULLCONTENT)`, which also works while the window is
  covered (not while minimised, and not for exclusive fullscreen).

The process declares itself per-monitor DPI aware so capture coordinates and
input coordinates are the same physical pixels.

### Alert and panel

When a dialog becomes present:

- The alert sound plays (bundled wav; `sound_file` overrides it) and repeats
  every `sound_repeat_s` (default 10, 0 disables) until answered or gone.
- A borderless, always-on-top panel appears at the top-right of the primary
  monitor, shown without taking focus:

```
┌──────────────────────────────┐
│ daeva                      × │
│ ┌──────────────────────────┐ │
│ │  live crop of the dialog │ │
│ └──────────────────────────┘ │
│ [ answer_______________ ] ⏎  │
└──────────────────────────────┘
```

- The crop refreshes on every watcher tick, so the timer, the remaining
  chances and a refreshed captcha image stay current.
- Clicking the field or pressing the global hotkey (default `ctrl+alt+c`)
  focuses the field. Enter sends, Esc or × hides the panel until the dialog
  next appears.
- When the dialog is gone the panel hides and the field is cleared.

### Relay

`relay` in config picks how the answer reaches the dialog:

- `paste` (default): the answer goes through the clipboard.
- `type`: the answer is typed key by key.
- `focus`: nothing is typed or clicked. The panel has no text field; its
  button (and the hotkey) brings the dialog's window to the foreground and
  the person types there on the real keyboard.

For `paste` and `type`, on Enter with a non-empty answer:

1. Remember the foreground window and pointer position.
2. Pick the target window: the one the dialog was captured from in `window`
   mode, otherwise the window under the dialog's `input` point. Bring it to
   the foreground. If it is not in front afterwards, or another window still
   covers the `input` point, stop: nothing is clicked or typed.
3. Click `input` and select all (Ctrl+A) so the answer replaces what is
   there. Then `paste`: save the clipboard text, put the answer on the
   clipboard, send Ctrl+V, wait `paste_settle_ms` (default 100), put the
   saved content back (text, images, file lists and rich text alike). Or
   `type`: send the characters one by one.
4. Submit according to `submit`: `click` (default, clicks `confirm`),
   `enter`, or `none`.
5. Restore the pointer position and the previous foreground window.

Clicks and keys use `SendInput`. In `type` mode, `typing = "scancode"`
(default) sends hardware scan codes with Shift where needed, which programs
reading raw input accept; `typing = "unicode"` sends Unicode characters for
ordinary apps. A `key_delay_ms` (default 30) spaces every key and click.

Nothing is relayed while the dialog was not seen on the latest check (it may
have just closed); the panel says so instead.

If the dialog is still present afterwards (wrong answer, new image), the
panel stays up with the field cleared and the sound does not replay for that
appearance.

### Tray and config

A tray icon offers Pause/Resume, Open config, Open log, Quit. Config is
`config.toml` next to the exe, written with defaults on first run. The log is
`neha-captcha.log` next to the exe, with detection events and relay steps
(never the typed answer).

The tray icon is checked every five seconds and added back when it is gone:
the taskbar is rebuilt when a monitor is switched, unplugged or powered off,
and the stock tray code deletes and re-adds its icon once on every display
change without noticing a failed add.

A second instance exits immediately.

### Layout

```
src/neha_captcha/
  app.py          wiring and lifecycle
  config.py       config.toml load/defaults
  profiles.py     profile loading, geometry mapping
  detect.py       multi-scale matching, presence state machine
  capture.py      screen and window sources
  panel.py        tkinter panel
  relay.py        answer relay sequence
  win32/          input.py, windows.py, hotkey.py, sound.py (ctypes only)
profiles/daeva/
tests/
```

Everything outside `win32/` and the window capture source imports and runs on
macOS; `win32/` modules raise a clear error on import elsewhere and are
replaced by fakes in tests.

### Tests

pytest, run on macOS and in CI:

- detection finds the anchor in `reference.png` pasted into a larger
  synthetic desktop at several scales and positions, and reports nothing on a
  frame without it
- geometry mapping from anchor position and scale to screen rectangles
- presence state machine (2 hits to appear, 3 misses to go)
- relay sequence against fake input and clipboard backends: order of focus,
  click, select-all, paste or type, submit, restore, for each `relay`,
  `submit` and `typing` mode; the clipboard is restored after `paste`;
  `focus` sends no input at all
- search region: a dialog in the centre is found with `search = "center"`,
  one in a corner only with `search = "full"`
- scancode mapping for letters, digits and shifted characters
- config defaults and overrides

### Build and release

`.github/workflows/build.yml` on `windows-latest`:

- on every push and PR: install, run pytest, build the exe with PyInstaller
  (one-file, windowed, profiles and sound bundled), upload it as a workflow
  artifact
- on a `v*` tag: additionally create a GitHub Release for the tag with
  `neha-captcha.exe` attached

Python 3.12, dependencies pinned in `requirements.txt`.

### Appearance

The panel uses the dark palette and type of vibe-coder-deck (black, `#1f2023`
card, `#8b7bff` brand, `#f5c542` highlight; small upper-case letter-spaced
labels): a card with a one-pixel border, a status dot and the profile name as
an eyebrow, the picture, the answer field with a brand-coloured focus ring
next to a SEND button, a hint line, the message line, and a footer with the
running version. Corners are rounded on Windows 11. The exe and the tray use
the same icon, drawn in code.

### Settings window

Tray › Settings (the tray icon's default action) opens a themed window with a
control for every key of `config.toml`, grouped as Detection, Answer, Alert,
Updates and Diagnostics. Save validates with the same rules as the file,
names any rejected value and saves nothing until it is fixed; otherwise it
rewrites `config.toml` (explanations included, hand-written comments are not
kept) and applies the settings at once by rebuilding the panel, controller,
watcher and hotkey. Tk, the tray icon and the threads keep running.

### Capture diagnostics

The watcher logs what it is capturing (how many areas, their sizes and
origins) whenever that changes, a capture error once per streak, and the
recovery. A check that takes two seconds or more is logged with how long
capture and detection each took, and a check that has not finished after ten
seconds is reported from the window thread, since a watcher stuck inside a
capture call cannot log. A monitor that is unplugged, powered off or switched to another
input changes the desktop, and these lines are how that shows up in the log.

### Capture that never returns

Windows can hold a screen read for seconds, or indefinitely, while a monitor
is switched to another input, unplugged or powered off (measured: 4.3 s and
4.5 s around a five-second switch, and one session that went silent for 22
minutes). Each capture therefore runs on a worker thread with a three-second
limit. A worker still stuck at the next check is left behind, since the call
cannot be interrupted, and a new grabber is made on a new thread; at most
three are left behind at a time and each closes its grabber when it finally
returns. The watcher keeps ticking and logging throughout.

With `debug = true`, the moment a dialog goes from present to gone a JPEG of
every captured area is saved to `debug/` (`lost-<date>-<time>-...`), the last
five events kept: the per-check debug picture is overwritten half a second
later, so this is the record of where the dialog went.

A windowed exe dies silently, so `faulthandler` writes a native crash to
`neha-captcha-crash.log` and Python errors on any thread go to the log.

### Update check

Twenty seconds after start and every six hours the app looks up the newest
release of `update_repo` and compares its tag with the running version.
Without a token the tag comes from the redirect of
`github.com/<repo>/releases/latest`, not from the REST API, whose anonymous
limit of 60 requests an hour per IP address is used up on shared networks; the
API is used only with a token. A newer one produces a tray notification, a "Get vX.Y.Z" tray menu
item and a link in the panel footer; each version is announced once. The link
opens the release page: nothing is downloaded or installed. A private
repository needs `github_token` (or `NEHA_CAPTCHA_GITHUB_TOKEN`); failures are
logged once and never interrupt the app. `update_check = false` turns it off.

### Elevation

The exe ships without an administrator manifest. Windows drops synthetic
input sent to a window whose process runs elevated, so before relaying the
tool compares its own elevation with the target window's process. If the
target is elevated and the tool is not, it does not relay: the panel shows
"run neha-captcha as administrator" and the log records it.

### Diagnostics

`debug = true` in config makes the watcher log the best match score and scale
per profile on every tick and save the last frame with the matched rectangles
drawn on it to `debug/` next to the exe (overwritten, one file per profile).
This is how a miss on a real machine gets diagnosed: a low score means the
anchor needs replacing with a crop taken from that machine, which the
`profiles/` override folder allows without a rebuild.

### Done

Done for this work is: tests green in CI and a release exe produced from a
tag. The owner runs it on their Windows machine; problems found there come
back through the log and the debug frame and are fixed as follow-ups.

## Decided by the owner

- Windows only; exe built by GitHub Actions and attached to the Release.
- Whole-screen capture, so it works for any window.
- The answer is pasted with Ctrl+V by default.
- The dialog always appears in the middle of the screen.
- Commits without a co-author trailer.

## Calls made by the designer (not decided by the owner)

- No administrator manifest; refuse to relay to an elevated target instead.
- Plain grayscale matching on the title-bar anchor, treating the bar as
  opaque. Only one sample exists (250x270, UI scale unknown); the debug
  output and the override folder are the answer if that proves wrong.
- Done ends at a release exe; verification on Windows is the owner's.

- Python over Go.
- Template matching on a fixed anchor crop instead of reading the title text.
- The `window` capture source, added because whole-screen capture cannot see
  a covered window.
- Panel shown without focus, with a global hotkey to jump into it.
- Tray icon, log file, config file next to the exe.
- Default `submit = "click"`; `typing = "scancode"` within `type` mode.
- The `focus` relay mode, for use where synthetic input is unwanted.
- Central 60% as the size of the default search region.
- Sweeping three scales per tick instead of all of them, trading up to about
  4 s before the first detection for a low idle CPU cost.

## Left to the builder

- Exact rectangles for the `daeva` profile, measured from `reference.png`.
- The alert sound itself.
- Panel styling.

## Known limits

- Exclusive-fullscreen programs hide always-on-top windows and cannot be
  captured by `window` mode; borderless or windowed mode is required.
- `paste` and `type` both send synthetic input (the click, Ctrl+A, Ctrl+V or
  the characters). A program protected against synthetic input may ignore or
  flag either one equally; only `focus` sends none.
- `paste` needs the dialog's text field to accept Ctrl+V. Where it does not,
  use `type`.
- Whole-screen capture assumes the dialog is visible on some monitor. If its
  window is covered, use `capture = "window"`.
- `window` capture assumes the target window is DPI aware. For one that is
  not, on a scaled display, the captured picture and the screen disagree in
  size and the click lands in the wrong place inside that window.
- The Windows-only modules cannot be run during development; the first run
  on Windows is the real test of capture in `window` mode, focus switching
  and typing.
