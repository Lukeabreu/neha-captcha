import json
import logging
import os
import shutil
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path

from .keys import mouse_button_for, scancode_for, shift_for

_HOST = "127.0.0.1"
_API_PORT = 3242
_USB_PORT = 3241
_REQUEST_TIMEOUT_S = 10

_SET1_TO_HID = {
    0x02: 0x1E, 0x03: 0x1F, 0x04: 0x20, 0x05: 0x21, 0x06: 0x22,
    0x07: 0x23, 0x08: 0x24, 0x09: 0x25, 0x0A: 0x26, 0x0B: 0x27,
    0x0C: 0x2D, 0x0D: 0x2E,
    0x10: 0x14, 0x11: 0x1A, 0x12: 0x08, 0x13: 0x15, 0x14: 0x17,
    0x15: 0x1C, 0x16: 0x18, 0x17: 0x0C, 0x18: 0x12, 0x19: 0x13,
    0x1E: 0x04, 0x1F: 0x16, 0x20: 0x07, 0x21: 0x09, 0x22: 0x0A,
    0x23: 0x0B, 0x24: 0x0D, 0x25: 0x0E, 0x26: 0x0F, 0x27: 0x33,
    0x28: 0x34, 0x29: 0x35, 0x2B: 0x31,
    0x2C: 0x1D, 0x2D: 0x1B, 0x2E: 0x06, 0x2F: 0x19, 0x30: 0x05,
    0x31: 0x11, 0x32: 0x10, 0x33: 0x36, 0x34: 0x37, 0x35: 0x38,
    0x39: 0x2C,
}

_NAMED_KEYS = {
    "ctrl": (0x01, 0), "control": (0x01, 0),
    "shift": (0x02, 0), "alt": (0x04, 0), "win": (0x08, 0),
    "enter": (0, 0x28), "esc": (0, 0x29), "backspace": (0, 0x2A),
    "tab": (0, 0x2B), "space": (0, 0x2C), "scrolllock": (0, 0x47),
    "pause": (0, 0x48), "capslock": (0, 0x39), "printscreen": (0, 0x46),
    "up": (0, 0x52), "down": (0, 0x51), "left": (0, 0x50), "right": (0, 0x4F),
    "insert": (0, 0x49), "delete": (0, 0x4C), "home": (0, 0x4A), "end": (0, 0x4D),
    "pageup": (0, 0x4B), "pagedown": (0, 0x4E), "contextmenu": (0, 0x65),
    "numlock": (0, 0x53), "numadd": (0, 0x57), "numsubtract": (0, 0x56),
    "nummultiply": (0, 0x55), "numdivide": (0, 0x54), "numdecimal": (0, 0x63),
    "numenter": (0, 0x58),
    **{f"num{number}": (0, 0x62 if number == 0 else 0x58 + number) for number in range(10)},
}


def _key(name: str) -> tuple[int, int]:
    name = name.strip().lower()
    if name in _NAMED_KEYS:
        return _NAMED_KEYS[name]
    if name.startswith("f") and name[1:].isdigit() and 1 <= int(name[1:]) <= 24:
        number = int(name[1:])
        return 0, 0x39 + number if number <= 12 else 0x5B + number
    if len(name) == 1:
        mapped = scancode_for(name)
        if mapped is not None and mapped[0] in _SET1_TO_HID:
            return 0, _SET1_TO_HID[mapped[0]]
    raise ValueError(f"unknown HID key '{name}'")


class ViiperClient:
    def __init__(
        self,
        executable: Path,
        workdir: Path,
        log: logging.Logger,
        host: str = _HOST,
        api_port: int = _API_PORT,
        usb_port: int = _USB_PORT,
        socket_factory=socket.create_connection,
        process_factory=subprocess.Popen,
        which=shutil.which,
    ) -> None:
        self.executable = executable
        self.workdir = workdir
        self.log = log
        self.host = host
        self.api_port = api_port
        self.usb_port = usb_port
        self._socket = socket_factory
        self._popen = process_factory
        self._which = which
        self._process = None
        self._usbip: str | None = None
        self._bus: int | None = None
        self._keyboard = None
        self._mouse = None

    def start(self) -> None:
        if self._bus is not None:
            return
        self._usbip = self._find_usbip()
        if self._usbip is None:
            raise OSError("usbip-win2 is not installed; run neha-captcha-setup.exe to install its driver")
        try:
            self._ensure_server()
            response = self._request("bus/create")
            self._bus = int(response["busId"])
            self._keyboard = self._add_device("keyboard")
            self._mouse = self._add_device("mouse")
        except Exception:
            self.close()
            raise

    def _find_usbip(self) -> str | None:
        found = self._which("usbip.exe") or self._which("usbip")
        if found is not None:
            return found
        registered = self._registered_usbip()
        if registered is not None:
            return registered
        program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        installed = Path(program_files) / "USBip" / "usbip.exe"
        return str(installed) if installed.is_file() else None

    def _registered_usbip(self) -> str | None:
        if sys.platform != "win32":
            return None
        import winreg

        key_name = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\{199505b0-b93d-4521-a8c7-897818e0205a}_is1"
        for view in (winreg.KEY_WOW64_64KEY, 0):
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_name, 0, winreg.KEY_READ | view) as key:
                    location, _ = winreg.QueryValueEx(key, "InstallLocation")
            except OSError:
                continue
            executable = Path(location.strip().strip('"')) / "usbip.exe"
            if executable.is_file():
                return str(executable)
        return None

    def _ensure_server(self) -> None:
        try:
            self._request("ping")
            return
        except OSError:
            pass
        if not self.executable.is_file():
            raise OSError("the bundled VIIPER server is missing")
        command = [
            str(self.executable), "server",
            f"--api.addr={self.host}:{self.api_port}",
            f"--usb.addr={self.host}:{self.usb_port}",
            "--no-tray",
            f"--log.file={self.workdir / 'viiper.log'}",
        ]
        environment = os.environ.copy()
        if self._usbip is not None and Path(self._usbip).is_absolute():
            environment["PATH"] = str(Path(self._usbip).parent) + os.pathsep + environment.get("PATH", "")
        server_directory = self.workdir / "viiper"
        server_directory.mkdir(parents=True, exist_ok=True)
        with (self.workdir / "viiper-stderr.log").open("wb") as errors:
            self._process = self._popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=errors,
                stderr=subprocess.STDOUT,
                cwd=server_directory,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                env=environment,
            )
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if self._process.poll() is not None:
                raise OSError(f"VIIPER exited with code {self._process.returncode}; see viiper.log and viiper-stderr.log")
            try:
                self._request("ping")
                return
            except OSError:
                time.sleep(0.05)
        raise OSError("VIIPER did not start within five seconds")

    def _request(self, path: str) -> dict:
        with self._socket((self.host, self.api_port), timeout=_REQUEST_TIMEOUT_S) as connection:
            connection.sendall(path.encode("utf-8") + b"\0")
            chunks = []
            while True:
                chunk = connection.recv(65536)
                if not chunk:
                    break
                chunks.append(chunk)
        if not chunks:
            return {}
        response = json.loads(b"".join(chunks).decode("utf-8"))
        if response.get("status", 200) >= 400:
            raise OSError(f"VIIPER {path}: {response.get('detail') or response.get('title')}")
        return response

    def _add_device(self, kind: str):
        response = self._request(f"bus/{self._bus}/add " + json.dumps({"type": kind}, separators=(",", ":")))
        device_id = str(response["devId"])
        connection = self._socket((self.host, self.api_port), timeout=2)
        try:
            connection.sendall(f"bus/{self._bus}/{device_id}\0".encode("ascii"))
            connection.settimeout(None)
            return connection
        except Exception:
            connection.close()
            raise

    def send_keyboard(self, modifiers: int, keys: tuple[int, ...]) -> None:
        if self._keyboard is None:
            raise OSError("VIIPER keyboard is not connected")
        if not 0 <= modifiers <= 0xFF or len(keys) > 255 or any(not 0 <= key <= 0xFF for key in keys):
            raise ValueError("invalid VIIPER keyboard state")
        self._keyboard.sendall(bytes((modifiers, len(keys), *keys)))

    def send_mouse(self, buttons: int, dx: int = 0, dy: int = 0) -> None:
        if self._mouse is None:
            raise OSError("VIIPER mouse is not connected")
        if not 0 <= buttons <= 0x1F:
            raise ValueError("invalid VIIPER mouse buttons")
        self._mouse.sendall(struct.pack("<Bhhhh", buttons, dx, dy, 0, 0))

    def close(self) -> None:
        for stream in (self._keyboard, self._mouse):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
        self._keyboard = self._mouse = None
        if self._bus is not None:
            try:
                self._request(f"bus/remove {self._bus}")
            except (OSError, ValueError, json.JSONDecodeError):
                pass
            self._bus = None
        if self._process is not None:
            process, self._process = self._process, None
            try:
                process.terminate()
            except OSError:
                pass
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try:
                    process.kill()
                except OSError:
                    pass
                try:
                    process.wait(timeout=2)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            except OSError:
                pass


class ViiperInput:
    backend = "viiper"

    def __init__(self, client: ViiperClient, fallback, key_delay_ms: int = 30) -> None:
        self.client = client
        self.fallback = fallback
        self._delay = key_delay_ms / 1000
        self._buttons = 0

    def set_key_delay(self, key_delay_ms: int) -> None:
        self._delay = key_delay_ms / 1000
        self.fallback.set_key_delay(key_delay_ms)

    def cursor_pos(self) -> tuple[int, int]:
        return self.fallback.cursor_pos()

    def set_cursor_pos(self, x: int, y: int) -> None:
        self.fallback.set_cursor_pos(x, y)

    def _sleep(self) -> None:
        if self._delay:
            time.sleep(self._delay)

    def _keys(self, modifiers: int, keys: tuple[int, ...] = ()) -> None:
        self.client.send_keyboard(modifiers, keys)
        self._sleep()

    def _release_keys(self) -> None:
        self._keys(0)

    def click(self, x: int, y: int) -> None:
        self.set_cursor_pos(x, y)
        self._sleep()
        self._mouse_buttons(1)
        self._mouse_buttons(0)

    def mouse_down(self, x: int, y: int) -> None:
        self.set_cursor_pos(x, y)
        self._sleep()
        self._mouse_buttons(1)

    def mouse_move(self, x: int, y: int) -> None:
        old_x, old_y = self.cursor_pos()
        dx, dy = x - old_x, y - old_y
        while dx or dy:
            step_x = max(-32768, min(32767, dx))
            step_y = max(-32768, min(32767, dy))
            self.client.send_mouse(self._buttons, step_x, step_y)
            self._sleep()
            dx -= step_x
            dy -= step_y

    def mouse_up(self, x: int, y: int) -> None:
        try:
            self.mouse_move(x, y)
        finally:
            self._mouse_buttons(0)

    def _mouse_buttons(self, buttons: int) -> None:
        self.client.send_mouse(buttons)
        self._buttons = buttons
        self._sleep()

    def key_combo(self, *keys: str, hold_s: float = 0.0) -> None:
        button = mouse_button_for(keys[-1]) if keys else None
        key_names = keys[:-1] if button is not None else keys
        modifiers = 0
        usages = []
        for key in key_names:
            modifier, usage = _key(key)
            modifiers |= modifier
            if usage:
                usages.append(usage)
        keyboard_active = bool(modifiers or usages)
        try:
            if keyboard_active:
                self._keys(modifiers, tuple(usages))
            if button is not None:
                self._mouse_buttons(self._buttons | (1 << button))
            if hold_s > self._delay:
                time.sleep(hold_s - self._delay)
        finally:
            try:
                if button is not None:
                    self._mouse_buttons(self._buttons & ~(1 << button))
            finally:
                if keyboard_active:
                    self._release_keys()

    def type_scancode(self, text: str) -> None:
        caps_lock = self.fallback.caps_lock()
        for character in text:
            mapped = scancode_for(character)
            code = _SET1_TO_HID.get(mapped[0]) if mapped is not None else None
            if mapped is None or code is None:
                self.type_unicode(character)
                continue
            _, shift = mapped
            modifiers = 0x02 if shift_for(character, shift, caps_lock) else 0
            try:
                self._keys(modifiers, (code,))
            finally:
                self._release_keys()

    def type_unicode(self, text: str) -> None:
        self.fallback.type_unicode(text)

    def close(self) -> None:
        try:
            self.client.send_keyboard(0, ())
            if self._buttons:
                self.client.send_mouse(0)
        except OSError:
            pass
        finally:
            self.client.close()
