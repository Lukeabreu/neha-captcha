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

    def key_combo(self, *keys):
        self.calls.append(("key_combo", *keys))

    def type_scancode(self, text):
        self.calls.append(("type_scancode", text))

    def type_unicode(self, text):
        self.calls.append(("type_unicode", text))


class FakeWindows:
    def __init__(self, calls, target=77, previous=11, elevated=False, self_elevated=False, focus_works=True):
        self.calls = calls
        self.target = target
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
