"""The computer's screen: it is started here, looked at, and worked with mouse and keyboard."""

from __future__ import annotations

import asyncio
import base64
import os
from pathlib import Path
from typing import Any

RUN = Path(os.environ.get("KEYSTONE_RUN", "/run/keystone"))
SCREEN, KEY = RUN / "screen.sock", RUN / "screen.key"
WIDTH, HEIGHT = (int(n) for n in os.environ.get("KEYSTONE_SCREEN", "1280x800").split("x"))
DOCK = 32 if os.environ.get("KEYSTONE_DESKTOP") else 0
"""How high the dock is, with `computer.desktop`; its look is in `dock.tint2rc`."""
DISPLAY = ":1"
KEYS = {"enter": "Return", "esc": "Escape", "escape": "Escape", "backspace": "BackSpace", "delete": "Delete",
        "tab": "Tab", "space": "space", "up": "Up", "down": "Down", "left": "Left", "right": "Right",
        "pageup": "Prior", "pagedown": "Next", "home": "Home", "end": "End", "control": "ctrl", "cmd": "super"}


class Refused(Exception):
    """What can't be done, in words for the agent."""


def keys(text: str) -> str:
    """`Control+Enter` as the screen's own names."""
    return "+".join(KEYS.get(k.strip().lower(), k.strip()) for k in text.split("+"))


async def run(*command: str) -> bytes:
    process = await asyncio.create_subprocess_exec(*command, stdout=asyncio.subprocess.PIPE,
                                                   stderr=asyncio.subprocess.PIPE)
    out, wrong = await process.communicate()
    if process.returncode:
        raise Refused(f"{command[0]} failed: {wrong.decode(errors='replace').strip()[-300:]}")
    return out


async def picture() -> dict[str, Any]:
    path = RUN / "screen.jpg"
    path.unlink(missing_ok=True)
    await run("scrot", "--pointer", "--quality", "80", str(path))
    return {"picture": base64.b64encode(path.read_bytes()).decode(), "width": WIDTH, "height": HEIGHT}


async def point_to(place: list[str]) -> None:
    here = await mouse()
    if [here["X"], here["Y"]] != place:  # `--sync` waits for it to move, for ever when it is there already
        await run("xdotool", "mousemove", "--sync", *place)


async def mouse() -> dict[str, str]:
    """Where it is, and over which window."""
    said = (await run("xdotool", "getmouselocation", "--shell")).decode()
    return dict(line.split("=", 1) for line in said.splitlines() if "=" in line)


async def use(step: dict[str, Any]) -> None:
    """One step of mouse or keyboard, where the mouse is."""
    do, text = step["do"], step.get("text") or ""
    if do in ("click", "double_click", "right_click"):
        await run("xdotool", "click", *(["--repeat", "2", "--delay", "80"] if do == "double_click" else []),
                  "3" if do == "right_click" else "1")
    elif do == "drag":
        await run("xdotool", "mousedown", "1")
        await run("xdotool", "mousemove", str(step["to_x"]), str(step["to_y"]))
        await run("xdotool", "mouseup", "1")
    elif do == "type":
        await run("xdotool", "type", "--delay", "15", "--", text)
    elif do == "press":
        await run("xdotool", "key", "--", keys(text))
    elif do == "scroll":
        await run("xdotool", "click", "--repeat", "5", "--delay", "20", "4" if text == "up" else "5")
    elif do == "wait":
        await asyncio.sleep(min(float(text or 2), 20))
    elif do != "move":
        raise Refused(f"the screen can't do '{do}'")


def new_key() -> None:
    """The key to a screen that is about to start: without it, whoever has the terminal could look at the browser and
    click in it."""
    RUN.mkdir(parents=True, exist_ok=True)
    for old in (SCREEN, KEY):
        old.unlink(missing_ok=True)
    KEY.touch(mode=0o600)
    parts = (b"", DISPLAY.lstrip(":").encode(), b"MIT-MAGIC-COOKIE-1", os.urandom(16))
    KEY.write_bytes(b"\xff\xff" + b"".join(len(part).to_bytes(2, "big") + part for part in parts))


async def begin() -> asyncio.subprocess.Process:
    """Start the screen with what manages its windows, and wait until it can be used."""
    os.environ |= {"DISPLAY": DISPLAY, "XAUTHORITY": str(KEY),
                   "KEYSTONE_HAND": str(Path(__file__).with_name("hand.py"))}
    new_key()
    screen = await asyncio.create_subprocess_exec(
        "Xvnc", DISPLAY, "-geometry", f"{WIDTH}x{HEIGHT}", "-depth", "24", "-SecurityTypes", "None",
        "-auth", str(KEY), "-rfbport", "-1", "-rfbunixpath", str(SCREEN), "-rfbunixmode", "0600",
        "-nolisten", "tcp", "-AlwaysShared",
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    for _ in range(100):
        if SCREEN.exists():
            break
        await asyncio.sleep(0.05)
    for program in (["openbox"], *([["tint2", "-c", str(Path(__file__).with_name("dock.tint2rc"))]] if DOCK else [])):
        await asyncio.create_subprocess_exec(*program, stdout=asyncio.subprocess.DEVNULL,
                                             stderr=asyncio.subprocess.DEVNULL)
    return screen
