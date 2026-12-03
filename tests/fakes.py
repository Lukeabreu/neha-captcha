class FakeInput:
    def __init__(self, calls, cursor=(5, 6)):
        self.calls = calls
        self._cursor = cursor

    def cursor_pos(self):
        return self._cursor

    def set_cursor_pos(self, x, y):
        self.calls.append(("set_cursor_pos", x, y))

    def click(self, x, y):
        self.calls.append(("click", x, y))

    def mouse_down(self, x, y):
        self.calls.append(("mouse_down", x, y))

    def mouse_move(self, x, y):
        self.calls.append(("mouse_move", x, y))

    def mouse_up(self, x, y):
        self.calls.append(("mouse_up", x, y))

    def key_combo(self, *keys, hold_s=0.0):
        self.calls.append(("key_combo", *keys))

    def type_scancode(self, text):
        self.calls.append(("type_scancode", text))

    def type_unicode(self, text):
        self.calls.append(("type_unicode", text))


class FakeWindows:
    def __init__(
        self, calls, target=77, previous=11, elevated=False, self_elevated=False, focus_works=True,
        covered_by=None, stays_covered=False,
    ):
        self.calls = calls
        self.target = target
        self._covered_by = covered_by
        self._stays_covered = stays_covered
        self._foreground = previous
        self._elevated = elevated
        self._self_elevated = self_elevated
        self._focus_works = focus_works

    def foreground(self):
        return self._foreground

    def set_foreground(self, hwnd):
        self.calls.append(("set_foreground", hwnd))
        if self._focus_works:
            self._foreground = hwnd
        return self._focus_works

    def window_at(self, x, y):
        self.calls.append(("window_at", x, y))
        if self._covered_by is not None and (self._stays_covered or self._foreground != self.target):
            return self._covered_by
        return self.target

    def is_elevated(self, hwnd):
        return self._elevated

    def self_elevated(self):
        return self._self_elevated


class FakeClipboard:
    def __init__(self, calls, text="old clip"):
        self.calls = calls
        self._text = text

    def get_text(self):
        return self._text

    def set_text(self, text):
        self.calls.append(("set_text", text))
        self._text = text

    def clear(self):
        self.calls.append(("clear",))
        self._text = None

    def snapshot(self):
        return ("snapshot", self._text)

    def restore(self, snapshot):
        self.calls.append(("restore", snapshot[1]))
        self._text = snapshot[1]
