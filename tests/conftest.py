import tkinter as tk

import pytest


@pytest.fixture(scope="session")
def _tk_session_root():
    # One interpreter for the whole run: creating and destroying many of them
    # makes Tcl intermittently fail to find its own library on Windows.
    try:
        root = tk.Tk()
    except tk.TclError as error:
        pytest.skip(f"no display for tkinter: {error}")
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture
def tk_root(_tk_session_root):
    yield _tk_session_root
    for child in _tk_session_root.winfo_children():
        child.destroy()
    _tk_session_root.update()
