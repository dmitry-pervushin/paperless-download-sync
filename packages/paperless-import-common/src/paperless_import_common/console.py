from __future__ import annotations

import os
import re
import sys
from typing import TextIO


YELLOW = "\033[33m"
GRAY = "\033[90m"
BRIGHT_BLUE = "\033[94m"
CYAN = "\033[36m"
RESET = "\033[0m"


def colors_enabled(stream: TextIO | None = None) -> bool:
    stream = stream or sys.stdout
    if "NO_COLOR" in os.environ:
        return False
    if os.environ.get("FORCE_COLOR", "").strip() not in ("", "0"):
        return True
    return bool(getattr(stream, "isatty", lambda: False)())


def colorize(value: str, color: str, stream: TextIO | None = None) -> str:
    if not colors_enabled(stream):
        return value
    return f"{color}{value}{RESET}"


def yellow(value: str) -> str:
    return colorize(value, YELLOW)


def gray(value: str) -> str:
    return colorize(value, GRAY)


def bright_blue(value: str) -> str:
    return colorize(value, BRIGHT_BLUE)


def progress(value: str) -> None:
    print(colorize(f"{value}...", CYAN), flush=True)


def download_progress(number: int, total: int, title: str, status: str) -> None:
    label = " ".join(title.split())
    result = " ".join(status.split())
    counter = bright_blue(f"[{number}/{total}]")
    print(f"{counter} {yellow(label)} — {gray(result)}", flush=True)


def safe_error(exc: BaseException) -> str:
    value = re.sub(r"(?:https?|wss?|blob)://[^\s<>\"']+", "<url>", str(exc))
    value = re.sub(r"(?i)\b(authorization|access_token|refresh_token|jsessionid|cookie|javax\.faces\.ViewState)[\"']?\s*[:=]\s*[\"']?[^\s,;}\"']+",
                   r"\1=<redacted>", value)
    return value[:2000]
