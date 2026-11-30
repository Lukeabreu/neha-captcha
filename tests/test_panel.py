import sys

import numpy as np

from neha_captcha.panel import Panel, fit_image


def make(tk_root, mode="paste"):
    events = {"submit": [], "dismiss": 0, "focus": 0}

    def dismiss():
        events["dismiss"] += 1

    def focus():
        events["focus"] += 1

    return Panel(tk_root, mode, events["submit"].append, dismiss, focus), events


def test_fit_image_keeps_aspect_and_converts_to_rgb():
    img = np.zeros((186, 234, 3), np.uint8)
    img[:, :, 0] = 255
    out = fit_image(img, 360)
    assert out.size == (360, 286) and out.getpixel((0, 0)) == (0, 0, 255)


def test_fit_image_never_upscales_more_than_twice():
    assert fit_image(np.zeros((10, 20, 3), np.uint8), 360).size == (40, 20)


def test_fit_image_shrinks_a_large_crop():
    assert fit_image(np.zeros((372, 468, 3), np.uint8), 360).size == (360, 286)


def test_fit_image_survives_an_empty_crop():
    assert fit_image(np.zeros((0, 0, 3), np.uint8), 360).size == (1, 1)


def test_starts_hidden_and_show_makes_it_visible(tk_root):
    p, _ = make(tk_root)
    assert not p.visible
    p.show("daeva")
    tk_root.update()
    assert p.visible
    # Tk on macOS does not report -topmost for a borderless window.
    if sys.platform == "win32":
        assert p.window.attributes("-topmost")


def test_enter_submits_the_typed_text(tk_root):
    p, events = make(tk_root)
    p.show("daeva")
    p.focus_entry()
    tk_root.update()
    p.entry.insert(0, "jrvlv")
    p.entry.event_generate("<Return>")
    tk_root.update()
    assert events["submit"] == ["jrvlv"] and p.visible


def test_escape_dismisses(tk_root):
    p, events = make(tk_root)
    p.show("daeva")
    p.focus_entry()
    tk_root.update()
    p.entry.event_generate("<Escape>")
    tk_root.update()
    assert events["dismiss"] == 1


def test_hide_and_clear(tk_root):
    p, _ = make(tk_root)
    p.show("daeva")
    p.entry.insert(0, "abc")
    p.set_message("could not focus the window")
    assert p.message.cget("text") == "could not focus the window"
    p.clear()
    assert p.entry.get() == "" and p.message.cget("text") == ""
    p.hide()
    assert not p.visible


def test_focus_mode_has_a_button_and_no_entry(tk_root):
    p, events = make(tk_root, "focus")
    p.show("daeva")
    assert p.entry is None
    p.focus_button.invoke()
    assert events["focus"] == 1
    p.clear()
    p.focus_entry()


def test_update_image_accepts_changing_sizes(tk_root):
    p, _ = make(tk_root)
    p.show("daeva")
    p.update_image(np.zeros((186, 234, 3), np.uint8))
    p.update_image(np.zeros((90, 300, 3), np.uint8))
    tk_root.update()
    assert p.image_label.winfo_reqwidth() >= 300


def test_show_uses_the_no_activate_hook_when_given(tk_root):
    shown = []
    p = Panel(tk_root, "paste", lambda a: None, lambda: None, lambda: None, show_no_activate=shown.append)
    p.show("daeva")
    assert len(shown) == 1 and isinstance(shown[0], int) and p.visible


def test_screen_rect_is_known_only_while_shown(tk_root):
    p, _ = make(tk_root)
    assert p.screen_rect() is None
    p.show("daeva")
    tk_root.update()
    rect = p.screen_rect()
    assert rect.w > 0 and rect.h > 0 and rect.y >= 0
    p.hide()
    assert p.screen_rect() is None


def spaced(text):
    return text.replace("\u200a", "")


def test_title_is_an_uppercase_eyebrow(tk_root):
    p, _ = make(tk_root)
    p.show("daeva")
    assert spaced(p.title.cget("text")) == "DAEVA"


def test_send_button_submits_the_typed_text(tk_root):
    p, events = make(tk_root)
    p.show("daeva")
    p.entry.insert(0, "jrvlv")
    p.send_button.invoke()
    assert events["submit"] == ["jrvlv"]


def test_focus_mode_has_no_send_button(tk_root):
    p, _ = make(tk_root, "focus")
    assert p.send_button is None


def test_footer_shows_the_version(tk_root):
    p = Panel(tk_root, "paste", lambda a: None, lambda: None, lambda: None, version="0.2.0")
    assert p.version_label.cget("text") == "v0.2.0"


def test_update_notice_appears_is_clickable_and_can_be_cleared(tk_root):
    clicks = []
    p, _ = make(tk_root)
    assert p.update_label.cget("text") == ""
    p.set_update("v0.3.0 available", lambda: clicks.append(1))
    p.show("daeva")
    tk_root.update()
    assert p.update_label.cget("text") == "v0.3.0 available"
    p.update_label.event_generate("<Button-1>")
    tk_root.update()
    assert clicks == [1]
    p.set_update(None)
    p.update_label.event_generate("<Button-1>")
    tk_root.update()
    assert p.update_label.cget("text") == "" and clicks == [1]


def test_panel_uses_the_shared_theme_colours(tk_root):
    from neha_captcha import theme

    p, _ = make(tk_root)
    assert p.card.cget("bg") == theme.PANEL and p.send_button.cget("bg") == theme.BRAND
    assert p.entry.cget("highlightcolor") == theme.BRAND
