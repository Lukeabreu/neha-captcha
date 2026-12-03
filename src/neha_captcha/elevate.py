"""Starting again as administrator.

Windows drops synthetic input aimed at a program more privileged than the
sender, so a game that runs elevated can only be driven by an elevated copy.
"""

import os
import subprocess
import sys
from collections.abc import Callable

# Marks the copy started by a restart, so a refused or failed elevation is not tried again.
ELEVATED_FLAG = "--elevated"


def should_elevate(args: list[str], wanted: bool, elevated: bool) -> bool:
    return wanted and not elevated and ELEVATED_FLAG not in args


def relaunch_command(args: list[str], executable: str, script: str | None) -> tuple[str, str]:
    """The program and the parameters of the elevated copy. `script` is None for the built exe."""
    parameters = [*args, ELEVATED_FLAG]
    if script is not None:
        parameters.insert(0, script)
    return executable, subprocess.list2cmdline(parameters)


def restart_elevated(args: list[str], run_elevated: Callable[[str, str], bool]) -> bool:
    """Asks Windows to start an elevated copy. False when it was refused, as when the prompt is declined."""
    script = None if getattr(sys, "frozen", False) else os.path.abspath(sys.argv[0])
    program, parameters = relaunch_command(args, sys.executable, script)
    # The one-file exe hands its unpacked folder to child processes; the copy must unpack its own.
    os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    try:
        return run_elevated(program, parameters)
    finally:
        os.environ.pop("PYINSTALLER_RESET_ENVIRONMENT", None)
