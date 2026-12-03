import os
import sys

from neha_captcha.elevate import ELEVATED_FLAG, relaunch_command, restart_elevated, should_elevate


def test_a_restart_is_wanted_only_once_and_only_when_it_would_change_something():
    assert should_elevate([], wanted=True, elevated=False)
    assert not should_elevate([], wanted=False, elevated=False)
    assert not should_elevate([], wanted=True, elevated=True)
    # The copy that was refused elevation, or lost it, must not ask again in a loop.
    assert not should_elevate([ELEVATED_FLAG], wanted=True, elevated=False)


def test_the_built_exe_restarts_itself_with_its_own_arguments():
    program, parameters = relaunch_command(["--debug dir", "x"], r"C:\Apps\neha-captcha.exe", None)
    assert program == r"C:\Apps\neha-captcha.exe"
    assert parameters == f'"--debug dir" x {ELEVATED_FLAG}'


def test_from_source_the_interpreter_is_given_the_script_again():
    program, parameters = relaunch_command([], r"C:\Python\python.exe", r"C:\My Code\run.py")
    assert program == r"C:\Python\python.exe"
    assert parameters == f'"C:\\My Code\\run.py" {ELEVATED_FLAG}'


def test_the_copy_is_told_to_unpack_itself_and_a_refusal_is_reported(monkeypatch):
    monkeypatch.delenv("PYINSTALLER_RESET_ENVIRONMENT", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Apps\neha-captcha.exe")
    seen = []

    def run_elevated(program, parameters):
        seen.append((program, parameters, os.environ.get("PYINSTALLER_RESET_ENVIRONMENT")))
        return len(seen) == 1

    assert restart_elevated([], run_elevated) is True
    assert restart_elevated([], run_elevated) is False
    assert seen == [(r"C:\Apps\neha-captcha.exe", ELEVATED_FLAG, "1")] * 2
    assert "PYINSTALLER_RESET_ENVIRONMENT" not in os.environ
