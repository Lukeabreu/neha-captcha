import tkinter as tk

import pytest


@pytest.fixture
def tk_root():
    try:
        root = tk.Tk()
    except tk.TclError as error:
        pytest.skip(f"no display for tkinter: {error}")
    root.withdraw()
    yield root
    root.destroy()
