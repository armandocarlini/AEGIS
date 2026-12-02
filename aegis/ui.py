"""Tiny terminal helpers (ANSI colours, also on Windows 10+)."""
import os
import sys

if os.name == "nt":
    os.system("")  # enables ANSI escape sequences in the Windows console
try:
    sys.stdout.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass

_C = {"g": "32", "r": "31", "y": "33", "b": "36", "o": "38;5;209", "d": "2", "h": "1"}


def c(text, *styles):
    if not sys.stdout.isatty() and not os.environ.get("FORCE_COLOR"):
        return str(text)
    return "".join(f"\033[{_C[s]}m" for s in styles) + str(text) + "\033[0m"


def say(text="", *styles):
    print(c(text, *styles) if styles else text, flush=True)


def title(text):
    say()
    say(f"━━ {text} " + "━" * max(0, 60 - len(text)), "o", "h")
