import sys

if sys.platform != "win32":
    raise ImportError("neha_captcha.win32 needs Windows")
