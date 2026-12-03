from PIL import Image

from neha_captcha import theme
from neha_captcha.mobile import PairingError
from neha_captcha.pairing import PairingWindow

NOW = [1_790_000_000.0]


def provider(name="TEST-PC", expires=300):
    calls = []

    def make():
        calls.append(1)
        payload = {
            "v": 1, "kind": "neha-captcha-pair", "url": "ws://192.168.1.20:8765/mobile",
            "pc_id": "pc-1", "name": name, "pairing_token": "token", "expires_at": NOW[0] + expires,
        }
        return payload, Image.new("RGB", (120, 120), "white")

    return make, calls


def open_pairing(tk_root, make, **kwargs):
    window = PairingWindow(tk_root, make, clock=lambda: NOW[0], **kwargs)
    tk_root.update()
    return window


def test_the_window_shows_the_pc_name_and_the_countdown(tk_root):
    make, calls = provider()
    window = open_pairing(tk_root, make)
    assert calls == [1] and window.is_open
    assert window.info.cget("text") == "PC: TEST-PC"
    assert window.expiry.cget("text") == "this code is valid for another 5:00"
    NOW[0] += 61
    window._tick()
    assert window.expiry.cget("text") == "this code is valid for another 3:59"
    window.close()
    assert not window.is_open


def test_an_expired_code_is_replaced_while_the_window_is_open(tk_root):
    make, calls = provider()
    window = open_pairing(tk_root, make)
    NOW[0] += 301
    window._tick()
    assert len(calls) == 2  # regenerated on the spot
    assert window.expiry.cget("text") == "this code is valid for another 5:00"


def test_a_pairing_error_is_shown_instead_of_a_qr(tk_root):
    def failing():
        raise PairingError("no private LAN address found")

    window = open_pairing(tk_root, failing)
    assert window.info.cget("text") == "no private LAN address found"
    assert window.info.cget("fg") == theme.WARN and window.expiry.cget("text") == ""
    window.close()


def test_the_code_keeps_its_size_on_an_ordinary_display_and_grows_on_a_dense_one(tk_root):
    make, _ = provider()
    window = open_pairing(tk_root, make)
    window.window.winfo_fpixels = lambda distance: 96.0
    window._reload()
    assert (window._photo.width(), window._photo.height()) == (120, 120)
    window.window.winfo_fpixels = lambda distance: 192.0
    window._reload()
    assert (window._photo.width(), window._photo.height()) == (240, 240)
    window.close()
