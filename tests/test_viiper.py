import json
import logging
import os
import sys
from unittest.mock import MagicMock

import pytest

from neha_captcha.viiper import ViiperClient, ViiperInput


class FakeClient:
    def __init__(self):
        self.keyboard = []
        self.mouse = []
        self.closed = False
        self.fallback = None

    def send_keyboard(self, modifiers, keys):
        self.keyboard.append((modifiers, keys))

    def send_mouse(self, buttons, dx=0, dy=0):
        self.mouse.append((buttons, dx, dy))
        if self.fallback is not None:
            x, y = self.fallback.cursor
            self.fallback.cursor = x + dx, y + dy

    def close(self):
        self.closed = True


class FakeFallback:
    def __init__(self, cursor=(0, 0), caps_lock=False):
        self.cursor = cursor
        self._caps_lock = caps_lock
        self.unicode = []

    def cursor_pos(self):
        return self.cursor

    def set_cursor_pos(self, x, y):
        self.cursor = x, y

    def caps_lock(self):
        return self._caps_lock

    def type_unicode(self, text):
        self.unicode.append(text)


def make_input(delay=0, caps_lock=False):
    client = FakeClient()
    fallback = FakeFallback(caps_lock=caps_lock)
    client.fallback = fallback
    return ViiperInput(client, fallback, delay), client, fallback


def test_key_combo_uses_hid_usages_and_releases_everything():
    inputs, client, _ = make_input()
    inputs.key_combo("ctrl", "alt", "g")
    assert client.keyboard == [(0x05, (0x0A,)), (0, ())]


def test_function_and_lock_keys_have_hid_usages():
    inputs, client, _ = make_input()
    inputs.key_combo("f13")
    inputs.key_combo("scrolllock")
    assert client.keyboard == [(0, (0x68,)), (0, ()), (0, (0x47,)), (0, ())]


def test_mouse_hotkey_uses_hid_buttons_without_keyboard_events():
    inputs, client, _ = make_input()
    inputs.key_combo("mouse4")
    assert client.keyboard == []
    assert client.mouse == [(0x08, 0, 0), (0, 0, 0)]


def test_mouse_hotkey_can_include_keyboard_modifiers():
    inputs, client, _ = make_input()
    inputs.key_combo("ctrl", "shift", "mouse5")
    assert client.keyboard == [(0x03, ()), (0, ())]
    assert client.mouse == [(0x10, 0, 0), (0, 0, 0)]


def test_navigation_and_numpad_keys_have_distinct_hid_usages():
    inputs, client, _ = make_input()
    inputs.key_combo("up")
    inputs.key_combo("numenter")
    inputs.key_combo("num0")
    assert client.keyboard == [(0, (0x52,)), (0, ()), (0, (0x58,)), (0, ()), (0, (0x62,)), (0, ())]


def test_scancode_typing_maps_ascii_and_shift_to_hid():
    inputs, client, _ = make_input()
    inputs.type_scancode("aA!?")
    assert client.keyboard == [
        (0, (0x04,)), (0, ()),
        (0x02, (0x04,)), (0, ()),
        (0x02, (0x1E,)), (0, ()),
        (0x02, (0x38,)), (0, ()),
    ]


def test_scancode_typing_respects_caps_lock():
    inputs, client, _ = make_input(caps_lock=True)
    inputs.type_scancode("aA")
    assert client.keyboard[0] == (0x02, (0x04,))
    assert client.keyboard[2] == (0, (0x04,))


def test_non_hid_text_uses_the_existing_unicode_backend():
    inputs, client, fallback = make_input()
    inputs.type_scancode("ç")
    assert fallback.unicode == ["ç"] and client.keyboard == []


def test_click_positions_the_pointer_and_uses_hid_buttons():
    inputs, client, fallback = make_input()
    inputs.click(100, 200)
    assert fallback.cursor == (100, 200)
    assert client.mouse == [(1, 0, 0), (0, 0, 0)]


def test_drag_uses_relative_hid_motion_and_releases_at_the_target():
    inputs, client, fallback = make_input()
    inputs.mouse_down(10, 20)
    inputs.mouse_move(15, 28)
    inputs.mouse_up(21, 30)
    assert fallback.cursor == (21, 30)
    assert client.mouse == [
        (1, 0, 0),
        (1, 5, 8),
        (1, 6, 2),
        (0, 0, 0),
    ]


def test_close_releases_keyboard_and_mouse_and_closes_the_client():
    inputs, client, _ = make_input()
    inputs.mouse_down(10, 20)
    inputs.close()
    assert client.keyboard[-1] == (0, ())
    assert client.mouse[-1] == (0, 0, 0)
    assert client.closed


class FakeSocket:
    def __init__(self, response=b""):
        self.response = response
        self.sent = []
        self.closed = False
        self.timeout = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def sendall(self, data):
        self.sent.append(data)

    def recv(self, size):
        response, self.response = self.response, b""
        return response

    def settimeout(self, timeout):
        self.timeout = timeout

    def close(self):
        self.closed = True


def client_with_socket(tmp_path, connection):
    return ViiperClient(
        tmp_path / "viiper.exe",
        tmp_path,
        logging.getLogger("test"),
        socket_factory=lambda address, timeout: connection,
        which=lambda name: "usbip.exe",
    )


def test_management_requests_are_null_terminated_json(tmp_path):
    connection = FakeSocket(b'{"busId":7}\n')
    client = client_with_socket(tmp_path, connection)
    assert client._request("bus/create") == {"busId": 7}
    assert connection.sent == [b"bus/create\0"]


def test_management_requests_allow_time_for_the_first_driver_attachment(tmp_path):
    timeouts = []
    client = ViiperClient(
        tmp_path / "viiper.exe", tmp_path, logging.getLogger("test"),
        socket_factory=lambda address, timeout: timeouts.append(timeout) or FakeSocket(),
        which=lambda name: "usbip.exe",
    )
    client._request("bus/create")
    assert timeouts == [10]


def test_management_errors_name_the_server_problem(tmp_path):
    problem = {"status": 409, "title": "Conflict", "detail": "busy"}
    client = client_with_socket(tmp_path, FakeSocket(json.dumps(problem).encode()))
    with pytest.raises(OSError, match="busy"):
        client._request("bus/create")


def test_device_stream_uses_the_returned_device_id(tmp_path, monkeypatch):
    stream = FakeSocket()
    client = client_with_socket(tmp_path, stream)
    client._bus = 7
    monkeypatch.setattr(client, "_request", lambda path: {"devId": "2"})
    assert client._add_device("keyboard") is stream
    assert stream.sent == [b"bus/7/2\0"] and stream.timeout is None


def test_keyboard_and_mouse_wire_packets(tmp_path):
    connection = FakeSocket()
    client = client_with_socket(tmp_path, connection)
    client._keyboard = connection
    client._mouse = connection
    client.send_keyboard(0x05, (0x04, 0x0A))
    client.send_mouse(1, -5, 8)
    assert connection.sent == [b"\x05\x02\x04\x0a", b"\x01\xfb\xff\x08\x00\x00\x00\x00\x00"]


def test_start_requires_the_usbip_driver_tool(tmp_path):
    client = ViiperClient(
        tmp_path / "viiper.exe", tmp_path, logging.getLogger("test"), which=lambda name: None
    )
    with pytest.raises(OSError, match="usbip-win2"):
        client.start()


def test_the_standard_usbip_install_location_is_used_without_a_global_path(tmp_path, monkeypatch):
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    executable = tmp_path / "USBip" / "usbip.exe"
    executable.parent.mkdir()
    executable.write_bytes(b"usbip")
    client = ViiperClient(
        tmp_path / "viiper.exe", tmp_path, logging.getLogger("test"), which=lambda name: None
    )
    assert client._find_usbip() == str(executable)


def test_the_registered_custom_usbip_install_location_is_used(tmp_path, monkeypatch):
    executable = tmp_path / "custom-usbip" / "usbip.exe"
    executable.parent.mkdir()
    executable.write_bytes(b"usbip")
    winreg = MagicMock()
    winreg.HKEY_LOCAL_MACHINE = 0
    winreg.KEY_WOW64_64KEY = 256
    winreg.KEY_READ = 1
    winreg.QueryValueEx.return_value = (str(executable.parent) + os.sep, 1)
    monkeypatch.setitem(sys.modules, "winreg", winreg)
    monkeypatch.setattr("neha_captcha.viiper.sys.platform", "win32")
    client = ViiperClient(
        tmp_path / "viiper.exe", tmp_path, logging.getLogger("test"), which=lambda name: None
    )
    assert client._find_usbip() == str(executable)


def test_key_delay_changes_without_recreating_the_virtual_devices():
    fallback = FakeFallback()
    changed = []
    fallback.set_key_delay = changed.append
    inputs = ViiperInput(FakeClient(), fallback, 30)
    inputs.set_key_delay(250)
    assert inputs._delay == 0.25 and changed == [250]


def test_a_failed_combo_still_releases_the_virtual_keyboard():
    class FailOnce(FakeClient):
        def send_keyboard(self, modifiers, keys):
            super().send_keyboard(modifiers, keys)
            if len(self.keyboard) == 1:
                raise OSError("disconnected")

    client = FailOnce()
    inputs = ViiperInput(client, FakeFallback(), 0)
    with pytest.raises(OSError, match="disconnected"):
        inputs.key_combo("ctrl", "v")
    assert client.keyboard == [(0x01, (0x19,)), (0, ())]


class FakeProcess:
    def __init__(self):
        self.returncode = None
        self.terminated = False
        self.killed = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True

    def wait(self, timeout):
        self.returncode = 0
        return 0

    def kill(self):
        self.killed = True


def test_missing_server_starts_the_bundled_loopback_server(tmp_path, monkeypatch):
    executable = tmp_path / "viiper.exe"
    executable.write_bytes(b"server")
    usbip = tmp_path / "USBip" / "usbip.exe"
    usbip.parent.mkdir()
    usbip.write_bytes(b"usbip")
    process = FakeProcess()
    commands = []
    client = ViiperClient(
        executable,
        tmp_path,
        logging.getLogger("test"),
        process_factory=lambda *args, **kwargs: commands.append((args, kwargs)) or process,
        which=lambda name: None,
    )
    client._usbip = str(usbip)
    calls = iter([OSError("offline"), {"server": "VIIPER"}])

    def request(path):
        result = next(calls)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(client, "_request", request)
    client._ensure_server()
    command = commands[0][0][0]
    assert command[:2] == [str(executable), "server"]
    assert "--api.addr=127.0.0.1:3242" in command and "--usb.addr=127.0.0.1:3241" in command
    assert "--no-tray" in command
    assert not any("require-localhost-auth" in argument for argument in command)
    assert commands[0][1]["env"]["PATH"].startswith(str(usbip.parent) + os.pathsep)
    assert commands[0][1]["cwd"] == tmp_path / "viiper"
    assert commands[0][1]["cwd"].is_dir()
    client.close()
    assert process.terminated and process.returncode == 0


def test_close_removes_only_the_client_bus_and_its_owned_process(tmp_path, monkeypatch):
    process = FakeProcess()
    client = ViiperClient(
        tmp_path / "viiper.exe", tmp_path, logging.getLogger("test"), which=lambda name: "usbip.exe"
    )
    client._process = process
    client._bus = 4
    client._keyboard = FakeSocket()
    requests = []
    monkeypatch.setattr(client, "_request", lambda path: requests.append(path) or {})
    client.close()
    assert requests == ["bus/remove 4"] and client._bus is None
    assert process.terminated and not process.killed


def test_a_failed_server_start_is_cleaned_up(tmp_path, monkeypatch):
    process = FakeProcess()
    client = ViiperClient(
        tmp_path / "viiper.exe", tmp_path, logging.getLogger("test"), which=lambda name: "usbip.exe"
    )
    client._process = process
    monkeypatch.setattr(client, "_ensure_server", lambda: (_ for _ in ()).throw(OSError("offline")))
    with pytest.raises(OSError, match="offline"):
        client.start()
    assert process.terminated and client._process is None
