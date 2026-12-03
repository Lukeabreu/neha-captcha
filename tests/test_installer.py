from pathlib import Path


def test_installed_app_launch_uses_shell_execute_for_the_uac_manifest():
    script = (Path("installer") / "setup.iss").read_text()
    launches = [
        line for line in script.splitlines()
        if line.startswith('Filename: "{app}\\neha-captcha.exe"')
    ]
    assert len(launches) == 2
    assert all("shellexec" in line for line in launches)
