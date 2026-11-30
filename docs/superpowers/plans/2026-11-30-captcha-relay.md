# Captcha Relay Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Windows tray app that detects a known verification dialog on screen, alerts, shows it in an always-on-top panel, and relays the answer the person types into the dialog.

**Architecture:** A watcher thread grabs frames and matches each profile's anchor image at several scales; a controller on the tkinter thread turns appear/update/gone events into panel, sound and relay actions. All Win32 calls live in `neha_captcha/win32/` behind small protocols, so everything else runs and is tested on macOS; Windows-only tests run in CI.

**Tech Stack:** Python 3.12, OpenCV (headless), numpy, mss, Pillow, pystray, tkinter, ctypes, pytest, PyInstaller, GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-11-30-captcha-relay-design.md`

## Global Constraints

- Windows 10/11 64-bit is the only supported target; every module outside `win32/` must import on macOS.
- The tool never reads, recognises or guesses captcha text. No OCR, model or solving service anywhere.
- No measure that hides the tool or its input from other software. Documented Windows APIs only.
- Commits carry no `Co-Authored-By` trailer.
- No ticket ids, PR numbers or branch names in comments; no comments that restate the code. A comment only for a non-obvious why.
- Dependencies pinned with `==` in `requirements.txt`.
- The typed answer is never written to the log.
- Local commands run from the worktree root with `.venv/bin/python` (created in Task 1).

## Review Focus

1. The target window cannot be brought to the foreground: nothing is clicked or typed, so the answer never lands in whatever app is in front (Task 5).
2. Capture raises (locked workstation, UAC prompt, display change): the watcher logs it and the next tick works (Task 4).
3. The dialog disappears between detection and Enter: nothing is sent and the panel hides (Task 6).
4. `config.toml` has a typo or an invalid value: that key falls back to its default with a logged warning and the app still starts (Task 1).
5. The answer contains a character with no US scan code in `type`/`scancode` mode: that character is sent as Unicode instead of being dropped (Task 5).

---

### Task 1: Project scaffold, paths and config

**Files:**
- Create: `pyproject.toml`, `requirements.txt`, `requirements-dev.txt`, `src/neha_captcha/__init__.py`, `src/neha_captcha/paths.py`, `src/neha_captcha/config.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Produces:
  - `paths.app_dir() -> Path` (folder of the exe when `sys.frozen`, else cwd)
  - `paths.resource_dir() -> Path` (`sys._MEIPASS` when frozen, else repo root)
  - `config.Config` frozen dataclass with defaults: `interval_ms=500, capture="screen", window_title="", search="center", profiles=(), relay="paste", submit="click", typing="scancode", key_delay_ms=30, hotkey="ctrl+alt+c", sound_file="", sound_repeat_s=10, debug=False`
  - `config.DEFAULT_CONFIG_TOML: str` (every key with its default and a one-line comment listing allowed values)
  - `config.load_config(path: Path) -> tuple[Config, list[str]]` (second item: warnings)

- [ ] **Step 1: Scaffold.** `pyproject.toml` with `[project] name="neha-captcha" version="0.1.0" requires-python=">=3.12"` and `[tool.pytest.ini_options] pythonpath=["src"] testpaths=["tests"] markers=["win32: needs a real Windows desktop"]`. `requirements.txt`: `mss`, `opencv-python-headless`, `numpy`, `Pillow`, `pystray`. `requirements-dev.txt`: `-r requirements.txt`, `pytest`, `pyinstaller`. Create the venv with `python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt`, then replace every name with the `==` version pip installed.

- [ ] **Step 2: Write the failing tests** in `tests/test_config.py`:

```python
def test_missing_file_is_written_with_defaults(tmp_path):
    cfg, warnings = load_config(tmp_path / "config.toml")
    assert cfg == Config()
    assert warnings == []
    assert tomllib.loads((tmp_path / "config.toml").read_text()) ["relay"] == "paste"

def test_overrides_are_read(tmp_path):
    (tmp_path / "config.toml").write_text('relay = "type"\ninterval_ms = 250\nprofiles = ["daeva"]\n')
    cfg, _ = load_config(tmp_path / "config.toml")
    assert (cfg.relay, cfg.interval_ms, cfg.profiles) == ("type", 250, ("daeva",))

@pytest.mark.parametrize("line,key", [
    ('relay = "telepathy"', "relay"), ('capture = "x"', "capture"), ('search = "x"', "search"),
    ('submit = "x"', "submit"), ('typing = "x"', "typing"),
    ('interval_ms = "fast"', "interval_ms"), ('interval_ms = 0', "interval_ms"),
])
def test_invalid_value_falls_back_with_warning(tmp_path, line, key):
    (tmp_path / "config.toml").write_text(line + "\n")
    cfg, warnings = load_config(tmp_path / "config.toml")
    assert getattr(cfg, key) == getattr(Config(), key)
    assert len(warnings) == 1 and key in warnings[0]

def test_unparseable_file_gives_defaults_and_warning(tmp_path):
    (tmp_path / "config.toml").write_text("relay = = =")
    cfg, warnings = load_config(tmp_path / "config.toml")
    assert cfg == Config() and len(warnings) == 1

def test_unknown_key_is_ignored_with_warning(tmp_path):
    (tmp_path / "config.toml").write_text('rellay = "type"\n')
    cfg, warnings = load_config(tmp_path / "config.toml")
    assert cfg == Config() and "rellay" in warnings[0]
```

- [ ] **Step 3: Run** `.venv/bin/python -m pytest tests/test_config.py -q`. Expected: fails on import.
- [ ] **Step 4: Implement** `paths.py` and `config.py`. Allowed values: `capture` screen|window, `search` center|full, `relay` paste|type|focus, `submit` click|enter|none, `typing` scancode|unicode; `interval_ms >= 50`, `key_delay_ms >= 0`, `sound_repeat_s >= 0`. An unparseable existing file is left untouched.
- [ ] **Step 5: Run** the same command. Expected: all pass.
- [ ] **Step 6: Commit** `feat: add project scaffold and config loading`.

---

### Task 2: Profiles and geometry

**Files:**
- Create: `src/neha_captcha/profiles.py`, `profiles/daeva/profile.toml`, `profiles/daeva/anchor.png`
- Test: `tests/test_profiles.py`

**Interfaces:**
- Produces:
  - `Rect(x, y, w, h)`, `Point(x, y)`: frozen int dataclasses
  - `Profile(name: str, anchor: np.ndarray, dialog: Rect, input: Point, confirm: Point, threshold: float)`; `anchor` is grayscale `uint8`; rectangles and points are relative to the anchor's top-left in reference pixels
  - `Placement(dialog: Rect, input: Point, confirm: Point)`: absolute coordinates
  - `load_profile(directory: Path) -> Profile`
  - `load_profiles(builtin_dir: Path, override_dir: Path | None, only: tuple[str, ...] = ()) -> list[Profile]` (a folder in `override_dir` replaces the builtin of the same name; a folder that fails to load is skipped; `only` filters by name)
  - `place(profile: Profile, anchor_x: int, anchor_y: int, scale: float) -> Placement`

- [ ] **Step 1: Create the daeva profile.** `anchor.png` is `reference.png[4:52, 45:205]` (160x48: the title and the "Enter the text you see in the image." line). `profile.toml`:

```toml
threshold = 0.85
dialog = [-37, -4, 234, 186]
input = [55, 149]
confirm = [80, 244]
```

- [ ] **Step 2: Write the failing tests:**

```python
DAEVA = Path("profiles/daeva")

def test_daeva_loads():
    p = load_profile(DAEVA)
    assert p.name == "daeva" and p.anchor.shape == (48, 160) and p.anchor.dtype == np.uint8
    assert p.threshold == 0.85 and p.dialog == Rect(-37, -4, 234, 186)

def test_place_at_scale_one_lands_on_reference_pixels():
    pl = place(load_profile(DAEVA), 45, 4, 1.0)
    assert pl.dialog == Rect(8, 0, 234, 186)
    assert pl.input == Point(100, 153) and pl.confirm == Point(125, 248)

def test_place_scales_offsets_and_sizes():
    pl = place(load_profile(DAEVA), 1000, 500, 2.0)
    assert pl.dialog == Rect(926, 492, 468, 372) and pl.input == Point(1110, 798)

def test_override_replaces_builtin_and_bad_folder_is_skipped(tmp_path):
    shutil.copytree(DAEVA, tmp_path / "daeva")
    (tmp_path / "daeva" / "profile.toml").write_text('threshold = 0.5\ndialog=[0,0,1,1]\ninput=[0,0]\nconfirm=[0,0]\n')
    (tmp_path / "broken").mkdir()
    ps = load_profiles(Path("profiles"), tmp_path)
    assert [p.name for p in ps] == ["daeva"] and ps[0].threshold == 0.5

def test_only_filters_by_name():
    assert load_profiles(Path("profiles"), None, only=("nope",)) == []
```

- [ ] **Step 3: Run** `.venv/bin/python -m pytest tests/test_profiles.py -q`. Expected: fails on import.
- [ ] **Step 4: Implement** `profiles.py`. `place` rounds each scaled value to the nearest int.
- [ ] **Step 5: Run.** Expected: all pass.
- [ ] **Step 6: Commit** `feat: add profiles, geometry and the daeva profile`.

---

### Task 3: Detection

**Files:**
- Create: `src/neha_captcha/detect.py`
- Test: `tests/test_detect.py`, `tests/helpers.py`

**Interfaces:**
- Consumes: `Rect`, `Profile`, `load_profile` (Task 2)
- Produces:
  - `Match(x: int, y: int, scale: float, score: float)`: anchor top-left in frame coordinates
  - `SCALES: tuple[float, ...]` = 0.5 to 2.5 in steps of 0.1
  - `search_region(width: int, height: int, mode: str) -> Rect` (`"center"`: the central 60% in each dimension; `"full"`: everything)
  - `best_match(frame_gray: np.ndarray, anchor: np.ndarray, region: Rect, prefer_scale: float | None = None, threshold: float = 0.85) -> Match | None`. Tries `prefer_scale` first and returns at once when it reaches `threshold`; otherwise returns the best over `SCALES`. `None` when the anchor fits the region at no scale.
  - `Presence(appear_after: int = 2, gone_after: int = 3)` with `.present: bool` and `.update(hit: bool) -> str | None` returning `"appeared"`, `"gone"` or `None`
  - `tests/helpers.py`: `desktop_with_dialog(width, height, x, y, scale) -> np.ndarray` (BGR noise-free mid-grey desktop with `reference.png` resized by `scale` pasted at `x, y`, clipped at the desktop edges)

- [ ] **Step 1: Write the failing tests:**

```python
ANCHOR = load_profile(Path("profiles/daeva")).anchor

@pytest.mark.parametrize("scale", [0.5, 0.8, 1.0, 1.3, 2.0, 2.5])
def test_finds_dialog_at_scale(scale):
    frame = gray(desktop_with_dialog(1920, 1080, 700, 300, scale))
    m = best_match(frame, ANCHOR, search_region(1920, 1080, "full"))
    assert m.score >= 0.85 and abs(m.scale - scale) <= 0.1
    assert abs(m.x - (700 + 45 * scale)) <= 3 and abs(m.y - (300 + 4 * scale)) <= 3

def test_empty_desktop_scores_below_threshold():
    frame = np.full((1080, 1920), 128, np.uint8)
    assert best_match(frame, ANCHOR, search_region(1920, 1080, "full")).score < 0.85

def test_center_region_is_central_sixty_percent():
    assert search_region(1000, 500, "center") == Rect(200, 100, 600, 300)
    assert search_region(1000, 500, "full") == Rect(0, 0, 1000, 500)

def test_corner_dialog_only_found_with_full_search():
    frame = gray(desktop_with_dialog(1920, 1080, 0, 0, 1.0))
    assert best_match(frame, ANCHOR, search_region(1920, 1080, "center")).score < 0.85
    assert best_match(frame, ANCHOR, search_region(1920, 1080, "full")).score >= 0.85

def test_match_coordinates_are_frame_coordinates_not_region_coordinates():
    frame = gray(desktop_with_dialog(1920, 1080, 800, 400, 1.0))
    m = best_match(frame, ANCHOR, search_region(1920, 1080, "center"))
    assert abs(m.x - 845) <= 2 and abs(m.y - 404) <= 2

def test_region_smaller_than_anchor_returns_none():
    assert best_match(np.zeros((20, 20), np.uint8), ANCHOR, Rect(0, 0, 20, 20)) is None

@pytest.mark.parametrize("scale", [1.0, 2.0])
def test_4k_frame_matches_within_budget(scale):
    frame = gray(desktop_with_dialog(3840, 2160, 1700, 900, scale))
    region = search_region(3840, 2160, "center")
    started = time.perf_counter()
    m = best_match(frame, ANCHOR, region)
    cold = time.perf_counter() - started
    started = time.perf_counter()
    best_match(frame, ANCHOR, region, prefer_scale=m.scale)
    warm = time.perf_counter() - started
    assert m.score >= 0.85 and cold < 3.0 and warm < 0.5

def test_presence_needs_two_hits_to_appear_and_three_misses_to_go():
    p = Presence()
    assert [p.update(h) for h in (True, True, True)] == [None, "appeared", None]
    assert [p.update(h) for h in (False, False, True, False, False, False)] == [None, None, None, None, None, "gone"]
    assert p.present is False
```

- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/test_detect.py -q`. Expected: fails on import.
- [ ] **Step 3: Implement** `detect.py` with `cv2.matchTemplate(..., cv2.TM_CCOEFF_NORMED)`. Search by resizing the region by `1/scale` and matching the anchor at its native size (larger dialogs then cost less, not more); map the hit back to frame coordinates. A flat region yields NaN or inf scores: treat non-finite as 0.
- [ ] **Step 4: Run.** Expected: all pass.
- [ ] **Step 5: Commit** `feat: add multi-scale anchor detection`.

---

### Task 4: Capture sources and watcher

**Files:**
- Create: `src/neha_captcha/capture.py`, `src/neha_captcha/watcher.py`
- Test: `tests/test_watcher.py`

**Interfaces:**
- Consumes: `Profile`, `Placement`, `place` (Task 2); `best_match`, `search_region`, `Presence` (Task 3); `Config` (Task 1)
- Produces:
  - `capture.Frame(image: np.ndarray, left: int, top: int)`: BGR `uint8`, origin in virtual-desktop pixels
  - `capture.ScreenSource().grab() -> list[Frame]`: one per monitor, via `mss`
  - `capture.WindowSource(title: str, find: Callable[[str], int], capture: Callable[[int], Frame | None]).grab() -> list[Frame]`: empty when no window title contains `title` (case-insensitive) or the capture returns `None`
  - `watcher.Detection(profile_name: str, placement: Placement, crop: np.ndarray, score: float, scale: float)`: `placement` in virtual-desktop coordinates, `crop` the dialog rectangle clipped to the frame
  - `watcher.Appeared(detection)`, `watcher.Updated(detection)`, `watcher.Gone(profile_name: str)`
  - `watcher.Watcher(source, profiles: list[Profile], search: str, on_debug: Callable[[str, Frame, Match | None], None] | None = None, log: logging.Logger | None = None)` with `.tick() -> list[Appeared | Updated | Gone]`

- [ ] **Step 1: Write the failing tests** with a `FakeSource` whose `grab()` pops frames from a list:

```python
def frames(*specs): ...  # each spec is None (empty desktop) or (x, y, scale) -> [Frame(desktop_with_dialog(1920,1080,x,y,scale), 0, 0)]

def test_appears_on_second_hit_then_updates():
    w = Watcher(FakeSource(frames((700, 300, 1.0), (700, 300, 1.0), (700, 300, 1.0))), [DAEVA], "full")
    a, b, c = w.tick(), w.tick(), w.tick()
    assert a == [] and isinstance(b[0], Appeared) and isinstance(c[0], Updated)
    assert b[0].detection.placement.input == Point(800, 453)
    assert b[0].detection.crop.shape[:2] == (186, 234)

def test_gone_after_three_misses():
    w = Watcher(FakeSource(frames((700,300,1.0), (700,300,1.0), None, None, None)), [DAEVA], "full")
    events = [w.tick() for _ in range(5)]
    assert events[2] == [] and events[3] == [] and events[4] == [Gone("daeva")]

def test_frame_origin_is_added_to_placement():
    src = FakeSource([[Frame(desktop_with_dialog(1920,1080,700,300,1.0), -1920, 0)]] * 2)
    w = Watcher(src, [DAEVA], "full"); w.tick()
    assert w.tick()[0].detection.placement.input == Point(800 - 1920, 453)

def test_dialog_on_second_monitor_is_found():
    empty = Frame(np.full((1080,1920,3), 128, np.uint8), 0, 0)
    second = Frame(desktop_with_dialog(1920,1080,700,300,1.0), 1920, 0)
    w = Watcher(FakeSource([[empty, second]] * 2), [DAEVA], "full"); w.tick()
    assert w.tick()[0].detection.placement.input == Point(800 + 1920, 453)

def test_capture_error_is_logged_and_next_tick_works(caplog):
    src = FakeSource([RuntimeError("desktop locked")] + frames((700,300,1.0), (700,300,1.0)))
    w = Watcher(src, [DAEVA], "full")
    assert w.tick() == [] and "desktop locked" in caplog.text
    w.tick(); assert isinstance(w.tick()[0], Appeared)

def test_no_frames_counts_as_a_miss():
    w = Watcher(FakeSource(frames((700,300,1.0), (700,300,1.0)) + [[], [], []]), [DAEVA], "full")
    assert [w.tick() for _ in range(5)][4] == [Gone("daeva")]

def test_crop_is_clipped_at_the_frame_edge():
    w = Watcher(FakeSource(frames((700,1000,1.0), (700,1000,1.0))), [DAEVA], "full"); w.tick()
    assert w.tick()[0].detection.crop.shape[0] == 1080 - 1000

def test_debug_callback_gets_every_tick():
    seen = []
    w = Watcher(FakeSource(frames(None)), [DAEVA], "full", on_debug=lambda *a: seen.append(a)); w.tick()
    assert seen[0][0] == "daeva" and seen[0][2].score < 0.85

def test_window_source_returns_nothing_when_window_missing():
    assert WindowSource("game", find=lambda t: 0, capture=lambda h: None).grab() == []
```

- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/test_watcher.py -q`. Expected: fails on import.
- [ ] **Step 3: Implement** `capture.py` and `watcher.py`. Per profile the watcher keeps one `Presence` and the last matched scale; a tick's hit for a profile is the best-scoring frame at or above `profile.threshold`. `ScreenSource` skips `mss`'s combined monitor 0 and drops the alpha channel. `tick` never raises.
- [ ] **Step 4: Run.** Expected: all pass.
- [ ] **Step 5: Commit** `feat: add capture sources and watcher`.

---

### Task 5: Key helpers and relay

**Files:**
- Create: `src/neha_captcha/keys.py`, `src/neha_captcha/relay.py`
- Test: `tests/test_keys.py`, `tests/test_relay.py`, `tests/fakes.py`

**Interfaces:**
- Consumes: `Placement` (Task 2), `Config` (Task 1)
- Produces:
  - `keys.scancode_for(ch: str) -> tuple[int, bool] | None`: set-1 scan code and whether Shift is needed, US layout: letters, digits, space and the printable ASCII symbols
  - `keys.parse_hotkey(text: str) -> tuple[int, int]`: `(modifiers, virtual_key)` with `MOD_ALT=1, MOD_CONTROL=2, MOD_SHIFT=4, MOD_WIN=8`; keys are letters, digits, `f1`..`f12`; `ValueError` otherwise
  - `keys.to_absolute(x, y, vleft, vtop, vwidth, vheight) -> tuple[int, int]`: 0..65535 over the virtual desktop
  - `relay.RelayResult`: enum `SENT, NEEDS_ADMIN, NO_WINDOW, NOT_FOCUSED`
  - Protocols the Win32 modules implement (Task 8):
    - `InputBackend`: `cursor_pos() -> tuple[int, int]`, `set_cursor_pos(x, y)`, `click(x, y)`, `key_combo(*keys: str)` (names: `ctrl`, `shift`, `alt`, `enter`, single letters), `type_scancode(text: str)`, `type_unicode(text: str)`
    - `WindowBackend`: `foreground() -> int`, `set_foreground(hwnd: int) -> bool`, `window_at(x, y) -> int` (top-level window, 0 for none), `is_elevated(hwnd: int) -> bool`, `self_elevated() -> bool`
    - `ClipboardBackend`: `get_text() -> str | None`, `set_text(text: str)`, `clear()`
  - `relay.relay_answer(answer: str, placement: Placement, cfg: Config, inp, win, clip, sleep=time.sleep) -> RelayResult`
  - `relay.focus_target(placement: Placement, win) -> RelayResult`
  - `tests/fakes.py`: `FakeInput`, `FakeWindows(target=77, previous=11, elevated=False, self_elevated=False, focus_works=True)`, `FakeClipboard(text)`, appending `(name, *args)` tuples to one shared `calls` list for actions and for `window_at`; the queries `foreground`, `cursor_pos`, `get_text`, `is_elevated` and `self_elevated` are not recorded. With `focus_works=False`, `foreground()` keeps returning `previous` after `set_foreground`

- [ ] **Step 1: Write the failing tests.** `tests/test_keys.py`:

```python
def test_scancodes():
    assert scancode_for("a") == (0x1E, False) and scancode_for("A") == (0x1E, True)
    assert scancode_for("1") == (0x02, False) and scancode_for("!") == (0x02, True)
    assert scancode_for("v") == (0x2F, False) and scancode_for(" ") == (0x39, False)
    assert scancode_for("ç") is None

def test_every_printable_ascii_has_a_scancode():
    assert all(scancode_for(chr(c)) for c in range(32, 127))

def test_parse_hotkey():
    assert parse_hotkey("ctrl+alt+c") == (3, 0x43) and parse_hotkey("Shift+F8") == (4, 0x77)
    for bad in ("", "ctrl+", "ctrl+alt", "hyper+c", "ctrl+cc"):
        with pytest.raises(ValueError): parse_hotkey(bad)

def test_to_absolute_handles_a_monitor_left_of_the_primary():
    assert to_absolute(-1920, 0, -1920, 0, 3840, 1080) == (0, 0)
    assert to_absolute(1919, 1079, -1920, 0, 3840, 1080) == (65535, 65535)
    assert to_absolute(0, 0, -1920, 0, 3840, 1080) == (32776, 0)
```

`tests/test_relay.py` (with `PL = Placement(Rect(0,0,10,10), Point(100, 153), Point(125, 248))`, cursor starting at `(5, 6)`):

```python
def names(calls): return [c[0] for c in calls]

def test_paste_sequence():
    r = relay_answer("jrvlv", PL, Config(), inp, win, clip, sleep=lambda s: None)
    assert r is RelayResult.SENT
    assert calls == [
        ("window_at", 100, 153), ("set_foreground", 77), ("click", 100, 153),
        ("key_combo", "ctrl", "a"), ("set_text", "jrvlv"), ("key_combo", "ctrl", "v"),
        ("set_text", "old clip"), ("click", 125, 248),
        ("set_cursor_pos", 5, 6), ("set_foreground", 11),
    ]

def test_paste_clears_clipboard_when_it_held_no_text():   # FakeClipboard(None)
    assert ("clear",) in calls and calls.index(("clear",)) > calls.index(("key_combo", "ctrl", "v"))

def test_type_scancode_and_unicode():
    # Config(relay="type") -> ("type_scancode", "jrvlv"); typing="unicode" -> ("type_unicode", "jrvlv"); no clipboard calls
def test_scancode_mode_sends_unmapped_characters_as_unicode():
    # answer "aço" -> ("type_scancode", "a"), ("type_unicode", "ç"), ("type_scancode", "o")
def test_submit_enter_and_none():
    # submit="enter" -> ("key_combo", "enter") instead of the confirm click; "none" -> neither
def test_elevated_target_is_refused_before_any_input():
    # FakeWindows(elevated=True) -> NEEDS_ADMIN and names(calls) == ["window_at"]
def test_elevated_target_is_fine_when_we_are_elevated_too():   # -> SENT
def test_no_window_under_the_input_point():                    # target=0 -> NO_WINDOW, no input
def test_focus_failure_sends_nothing():
    # focus_works=False -> NOT_FOCUSED; no click, key_combo, type_* or clipboard call
def test_delay_between_actions_uses_key_delay_and_waits_before_restoring_clipboard():
    # sleeps recorded with Config(key_delay_ms=30): every value is 0.03 except one 0.1 right after ctrl+v
def test_focus_target_only_changes_foreground():
    # focus_target(PL, win) -> SENT; calls == [("window_at", 100, 153), ("set_foreground", 77)]
```

- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/test_keys.py tests/test_relay.py -q`. Expected: fails on import.
- [ ] **Step 3: Implement** `keys.py` and `relay.py`. "Focused" means `win.foreground() == target` after `set_foreground`, whatever it returned. `relay.py` does no logging of `answer`.
- [ ] **Step 4: Run.** Expected: all pass.
- [ ] **Step 5: Commit** `feat: add relay sequence and key helpers`.

---

### Task 6: Alert timer and controller

**Files:**
- Create: `src/neha_captcha/alert.py`, `src/neha_captcha/controller.py`
- Test: `tests/test_controller.py`

**Interfaces:**
- Consumes: `Appeared`, `Updated`, `Gone`, `Detection` (Task 4); `RelayResult` (Task 5); `Config` (Task 1)
- Produces:
  - `alert.AlertTimer(repeat_s: int)`: `.appeared(now: float) -> bool`, `.due(now: float) -> bool`, `.answered()`, `.gone()`. `appeared` is always `True`; `due` is `True` once every `repeat_s` after the last play, never after `answered()`, never when `repeat_s == 0`
  - `controller.PanelPort` protocol (Task 7 implements): `show(title: str)`, `hide()`, `update_image(bgr: np.ndarray)`, `focus_entry()`, `clear()`, `set_message(text: str)`, `visible: bool`
  - `controller.Controller(cfg: Config, panel: PanelPort, play_sound: Callable[[], None], relay: Callable[[str, Placement], RelayResult], focus: Callable[[Placement], RelayResult], clock: Callable[[], float] = time.monotonic, log: logging.Logger | None = None)` with `.handle(events: list)`, `.submit(answer: str)`, `.dismiss()`, `.hotkey()`, `.paused: bool`
  - Message copy: `NEEDS_ADMIN` -> `"run neha-captcha as administrator"`; `NO_WINDOW` and `NOT_FOCUSED` -> `"could not focus the window"`

- [ ] **Step 1: Write the failing tests** with a `FakePanel` recording calls and a controllable clock:

```python
def test_appear_plays_sound_and_shows_panel_with_image():
    # handle([Appeared(det)]) -> sound played once, panel.show("daeva"), update_image called, panel.visible
def test_update_refreshes_image_without_replaying_sound()
def test_sound_repeats_every_ten_seconds_until_answered():
    # clock 0: Appeared; 9.9: Updated -> 1 play; 10.0: Updated -> 2 plays; submit ok; 25.0: Updated -> still 2
def test_gone_hides_and_clears():
    # handle([Gone("daeva")]) -> panel.hide(), panel.clear(), visible False
def test_submit_relays_and_clears_field():
    # submit("jrvlv") -> relay called with ("jrvlv", det.placement); panel.clear(); panel stays visible
def test_submit_with_blank_answer_does_nothing()          # "" and "   " -> relay not called
def test_submit_after_the_dialog_is_gone_sends_nothing():
    # Appeared, Gone, then submit("jrvlv") -> relay not called, panel hidden
def test_relay_failure_shows_message_and_keeps_answer():
    # relay returns NEEDS_ADMIN -> set_message("run neha-captcha as administrator"), clear NOT called
def test_dismiss_hides_until_next_appearance():
    # dismiss(); Updated -> still hidden, no sound; Gone; Appeared -> shown again
def test_hotkey_focuses_entry_or_target():
    # relay != "focus": hotkey() -> panel.focus_entry(); relay == "focus": hotkey() -> focus(det.placement)
def test_hotkey_without_a_dialog_does_nothing()
def test_paused_ignores_events_and_hides():
    # paused = True; handle([Appeared(det)]) -> nothing shown, no sound
def test_answer_never_reaches_the_log(caplog):
    # submit("jrvlv") at DEBUG level -> "jrvlv" not in caplog.text
```

- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/test_controller.py -q`. Expected: fails on import.
- [ ] **Step 3: Implement** `alert.py` and `controller.py`. The controller tracks one dialog at a time (the first that appeared); events for other profiles are ignored until it is gone.
- [ ] **Step 4: Run.** Expected: all pass.
- [ ] **Step 5: Commit** `feat: add alert timer and controller`.

---

### Task 7: Panel

**Files:**
- Create: `src/neha_captcha/panel.py`
- Test: `tests/test_panel.py`

**Interfaces:**
- Consumes: `PanelPort` (Task 6)
- Produces:
  - `panel.fit_image(bgr: np.ndarray, max_width: int = 360) -> PIL.Image.Image`: RGB, never upscaled beyond 2x, aspect kept
  - `panel.Panel(root: tk.Tk, relay_mode: str, on_submit: Callable[[str], None], on_dismiss: Callable[[], None], on_focus: Callable[[], None], show_no_activate: Callable[[int], None] | None = None)` implementing `PanelPort`

- [ ] **Step 1: Write the failing tests.** Tests needing a display use a `tk_root` fixture that calls `pytest.skip` when `tk.Tk()` raises `TclError`:

```python
def test_fit_image_keeps_aspect_and_converts_to_rgb():
    img = np.zeros((186, 234, 3), np.uint8); img[:, :, 0] = 255
    out = fit_image(img, 360)
    assert out.size == (360, 286) and out.getpixel((0, 0)) == (0, 0, 255)

def test_fit_image_never_upscales_more_than_twice():
    assert fit_image(np.zeros((10, 20, 3), np.uint8), 360).size == (40, 20)

def test_fit_image_shrinks_a_large_crop():
    assert fit_image(np.zeros((372, 468, 3), np.uint8), 360).size == (360, 286)

def test_enter_submits_the_typed_text(tk_root):
    got = []; p = Panel(tk_root, "paste", got.append, lambda: None, lambda: None)
    p.show("daeva"); p.entry.insert(0, "jrvlv"); p.entry.event_generate("<Return>"); tk_root.update()
    assert got == ["jrvlv"] and p.visible

def test_escape_dismisses(tk_root)                 # <Escape> -> on_dismiss called once
def test_hide_and_clear(tk_root)                   # hide() -> visible False; clear() -> entry empty, message empty
def test_focus_mode_has_a_button_and_no_entry(tk_root):
    # Panel(root, "focus", ...) -> p.entry is None; invoking p.focus_button calls on_focus
def test_update_image_accepts_changing_sizes(tk_root)   # two crops of different shape, no exception
```

- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/test_panel.py -q`. Expected: fails on import.
- [ ] **Step 3: Implement** `panel.py`: a borderless (`overrideredirect`) `Toplevel` with `-topmost`, placed 16 px from the top-right of the primary monitor, dark background. Layout top to bottom: title and ×, image, entry (or the "go to window" button in focus mode), message line. `show` uses `show_no_activate(hwnd)` when given, plain `deiconify` otherwise, and never calls `focus_force`. `focus_entry` does force focus.
- [ ] **Step 4: Run.** Expected: all pass (or skip without a display).
- [ ] **Step 5: Commit** `feat: add always-on-top panel`.

---

### Task 8: Win32 backends

**Files:**
- Create: `src/neha_captcha/win32/__init__.py`, `win32/input.py`, `win32/windows.py`, `win32/clipboard.py`, `win32/hotkey.py`, `win32/sound.py`
- Test: `tests/test_win32.py`

**Interfaces:**
- Consumes: `keys.scancode_for`, `keys.parse_hotkey`, `keys.to_absolute`, the three protocols (Task 5); `capture.Frame` (Task 4)
- Produces:
  - `win32/__init__.py`: raises `ImportError("neha_captcha.win32 needs Windows")` when `sys.platform != "win32"`
  - `input.Input(key_delay_ms: int)` implementing `InputBackend` with `SendInput` (mouse: `MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK`; scan codes: `KEYEVENTF_SCANCODE`; Unicode: `KEYEVENTF_UNICODE`), plus `input.send_input_available() -> bool`
  - `windows.Windows()` implementing `WindowBackend` (`window_at` resolves to the root window with `GetAncestor(GA_ROOT)`), plus module functions `set_dpi_aware()`, `single_instance(name: str) -> bool` (named mutex; `False` when already held), `find_window_by_title(substring: str) -> int`, `capture_window(hwnd: int) -> Frame | None` (`PrintWindow` with `PW_RENDERFULLCONTENT`; `None` when minimised), `show_no_activate(hwnd: int)`, `virtual_desktop() -> tuple[int, int, int, int]`
  - `clipboard.Clipboard()` implementing `ClipboardBackend` (`CF_UNICODETEXT`; `OpenClipboard` retried up to 5 times, 20 ms apart)
  - `hotkey.HotkeyThread(modifiers: int, vk: int, on_press: Callable[[], None])` with `.start()` and `.stop()`; `.registered: bool` after start
  - `sound.play(path: Path)`: asynchronous, returns at once

- [ ] **Step 1: Write the tests.** The whole file is skipped off Windows (`pytestmark = [pytest.mark.win32, pytest.mark.skipif(sys.platform != "win32", reason="Windows only")]`). A session fixture skips the input tests with the reason `"SendInput is not available in this session"` when `send_input_available()` is false.

```python
def test_clipboard_round_trip():
    c = Clipboard(); c.set_text("olá ✓"); assert c.get_text() == "olá ✓"
    c.clear(); assert c.get_text() is None

def test_windows_basics():
    w = Windows(); assert isinstance(w.foreground(), int) and isinstance(w.self_elevated(), bool)
    vx, vy, vw, vh = virtual_desktop(); assert vw > 0 and vh > 0

def test_single_instance_refuses_the_second_holder():
    assert single_instance("neha-captcha-test") is True and single_instance("neha-captcha-test") is False

def test_screen_source_returns_a_frame():
    f = ScreenSource().grab(); assert f and f[0].image.ndim == 3 and f[0].image.shape[2] == 3

def test_capture_window_returns_the_window_pixels(tk_root):
    # a 300x200 red Toplevel -> capture_window(hwnd).image is mostly red; find_window_by_title finds it by title

@pytest.mark.parametrize("cfg", [Config(submit="none"), Config(relay="type", submit="none"),
                                 Config(relay="type", typing="unicode", submit="none")])
def test_relay_lands_in_a_real_text_field(tk_root, cfg):
    # topmost Toplevel with an Entry pre-filled with "stale"; Placement.input = centre of the entry on screen.
    # Run relay_answer("jrvlv", ...) with the real Input/Windows/Clipboard in a thread while the test pumps
    # tk_root.update() until the thread ends, then pumps 200 ms more.
    # assert entry.get() == "jrvlv" and result is RelayResult.SENT

def test_hotkey_thread_registers_and_stops():
    t = HotkeyThread(*parse_hotkey("ctrl+alt+f11"), lambda: None); t.start()
    assert t.registered; t.stop()
```

- [ ] **Step 2: Implement** the five modules with `ctypes` only. Set `argtypes`/`restype` on every function that takes or returns a handle or pointer (64-bit handles are truncated otherwise). `set_foreground` falls back to `AttachThreadInput` with the foreground thread when the plain call does not take.
- [ ] **Step 3: Run** `.venv/bin/python -m pytest -q` on macOS. Expected: the suite passes and `tests/test_win32.py` reports skipped. These tests first run for real in Task 10.
- [ ] **Step 4: Commit** `feat: add Win32 input, window, clipboard, hotkey and sound backends`.

---

### Task 9: App wiring, tray, diagnostics and self-check

**Files:**
- Create: `src/neha_captcha/app.py`, `src/neha_captcha/debug.py`, `run.py`, `assets/alert.wav`, `scripts/make_alert.py`
- Test: `tests/test_app.py`

**Interfaces:**
- Consumes: everything above
- Produces:
  - `debug.save_debug_frame(directory: Path, profile_name: str, frame: Frame, match: Match | None, profile: Profile) -> Path`: writes `<directory>/<profile_name>.png` with the matched anchor and dialog rectangles drawn (nothing drawn when `match` is `None`), overwriting
  - `app.build_watcher(cfg: Config, profiles: list[Profile], debug_dir: Path | None, log) -> Watcher`
  - `app.selfcheck(app_dir: Path, resource_dir: Path, source=None) -> int`: loads config and profiles, requires the bundled `daeva` profile, runs one watcher tick, returns 0; logs the exception and returns 1 on any failure
  - `app.main(argv: list[str] | None = None) -> int`: `--selfcheck` runs `selfcheck` and exits with its code
  - `run.py`: `sys.exit(main())`, the PyInstaller entry point

- [ ] **Step 1: Generate the sound.** `scripts/make_alert.py` writes `assets/alert.wav` with the `wave` module: two 150 ms sine tones (880 Hz then 1320 Hz), 16-bit mono 22050 Hz, 10 ms fades. Run it and commit the wav.

- [ ] **Step 2: Write the failing tests:**

```python
def test_selfcheck_passes_from_the_repo(tmp_path):
    src = FakeSource([[Frame(np.full((1080,1920,3), 128, np.uint8), 0, 0)]])
    assert selfcheck(tmp_path, Path("."), source=src) == 0
    assert (tmp_path / "config.toml").exists()

def test_selfcheck_fails_without_bundled_profiles(tmp_path):
    assert selfcheck(tmp_path, tmp_path, source=FakeSource([[]])) == 1

def test_debug_frame_is_written_and_overwritten(tmp_path):
    frame = Frame(desktop_with_dialog(1920,1080,700,300,1.0), 0, 0)
    p = save_debug_frame(tmp_path, "daeva", frame, Match(745, 304, 1.0, 0.99), DAEVA)
    assert p == tmp_path / "daeva.png" and cv2.imread(str(p)).shape == (1080, 1920, 3)
    save_debug_frame(tmp_path, "daeva", frame, None, DAEVA); assert len(list(tmp_path.iterdir())) == 1

def test_debug_config_wires_the_debug_sink(tmp_path):
    w = build_watcher(Config(debug=True), [DAEVA], tmp_path, logging.getLogger("t"))
    w.source = FakeSource([[Frame(np.full((1080,1920,3), 128, np.uint8), 0, 0)]]); w.tick()
    assert (tmp_path / "daeva.png").exists()

def test_alert_wav_is_bundled():
    with wave.open("assets/alert.wav") as f: assert f.getnframes() > 0
```

- [ ] **Step 3: Run** `.venv/bin/python -m pytest tests/test_app.py -q`. Expected: fails on import.
- [ ] **Step 4: Implement** `debug.py` and `app.py`. `main` on Windows, in order: `set_dpi_aware()`; `single_instance("neha-captcha")` (exit 0 when already running); rotating log `neha-captcha.log` in `app_dir()` (1 MB, 2 backups); `load_config` and log each warning; `load_profiles(resource_dir()/"profiles", app_dir()/"profiles", cfg.profiles)`; hidden `tk.Tk()` root; `Panel`; `Controller` wired to the real backends; a daemon watcher thread calling `tick()` every `interval_ms` and handing events to the Tk thread through a `queue.Queue` drained with `root.after(50, ...)`; `HotkeyThread` (an unparseable or unregistrable hotkey is logged and skipped, the app keeps running); `pystray` icon (a 64x64 Pillow-drawn icon) on its own thread with Pause/Resume, Open config, Open log, Quit. The alert sound is `cfg.sound_file` when set and the file exists, else `resource_dir()/"assets"/"alert.wav"`. In debug mode the watcher's `on_debug` logs `profile score scale` per tick and calls `save_debug_frame` into `app_dir()/"debug"`. Off Windows, `main` without `--selfcheck` prints `neha-captcha runs on Windows only` and returns 1.
- [ ] **Step 5: Run** `.venv/bin/python -m pytest -q`. Expected: suite passes. The built exe's own self-check runs in CI (Task 10).
- [ ] **Step 6: Commit** `feat: wire the app, tray, diagnostics and self-check`.

---

### Task 10: Build and release workflow

**Files:**
- Create: `.github/workflows/build.yml`

**Interfaces:**
- Consumes: `run.py`, `requirements-dev.txt`, `profiles/`, `assets/`

- [ ] **Step 1: Write the workflow.** Triggers: `push` (branches and `v*` tags) and `pull_request`. One job on `windows-latest`, `permissions: contents: write`, steps:
  1. `actions/checkout`
  2. `actions/setup-python` with `python-version: "3.12"` and pip cache
  3. `pip install -r requirements-dev.txt`
  4. `python -m pytest -q -rs` (the Windows-only tests run here; `-rs` prints any skip reason)
  5. `pyinstaller --onefile --windowed --name neha-captcha --paths src --add-data "profiles;profiles" --add-data "assets;assets" --hidden-import pystray._win32 run.py`
  6. Self-check the built exe in PowerShell: `$p = Start-Process dist\neha-captcha.exe -ArgumentList '--selfcheck' -Wait -PassThru; if ($p.ExitCode -ne 0) { Get-Content dist\neha-captcha.log; exit 1 }`
  7. `actions/upload-artifact` with `dist/neha-captcha.exe`
  8. Only when `startsWith(github.ref, 'refs/tags/v')`: `gh release create "$env:GITHUB_REF_NAME" dist/neha-captcha.exe --title "$env:GITHUB_REF_NAME" --generate-notes` with `GH_TOKEN: ${{ github.token }}`
- [ ] **Step 2: Commit** `ci: build, test and release the Windows exe`.
- [ ] **Step 3: Push the branch and watch the run:** `git push -u origin feat/mvp`, then `gh run watch --exit-status`. Expected: green, with the Windows-only tests passed rather than skipped (read the `-rs` summary).
- [ ] **Step 4: Fix what the first real Windows run shows.** Each fix is its own commit with a test where one is possible. Repeat Step 3 until green.
- [ ] **Step 5: Stop before releasing.** Merging to `main` and pushing the `v0.1.0` tag publish the exe; that is the owner's go-ahead to give.
