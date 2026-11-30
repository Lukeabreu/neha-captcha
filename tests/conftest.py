import time
import tkinter as tk

import pytest


@pytest.fixture(scope="session")
def _tk_session_root():
    # One interpreter for the whole run: creating and destroying many of them
    # makes Tcl intermittently fail to find its own library on Windows.
    root = None
    # On Windows runners Tcl now and then fails to find its own library on the first try.
    for attempt in range(4):
        try:
            root = tk.Tk()
            break
        except tk.TclError as error:
            failure = error
            time.sleep(0.5)
    if root is None:
        pytest.skip(f"no display for tkinter: {failure}")
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture
def tk_root(_tk_session_root):
    yield _tk_session_root
    for child in _tk_session_root.winfo_children():
        child.destroy()
    _tk_session_root.update()
