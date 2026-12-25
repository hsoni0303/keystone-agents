"""Starting, asking and ending a sandbox, whoever provides it: ours, or one of Deep Agents' providers."""

from __future__ import annotations

from typing import Any, Literal

Cause = Literal["stopped", "memory", "ended", "late"]
"""Why a sandbox can't be used any more: it stopped by itself or was stopped (no fault of the code, as far as can be
told); its code used more memory than there is; its code ended the program; or a step could not be stopped in time."""


def started(box: Any) -> None:
    """Start a sandbox. A hosted one of Deep Agents' providers is running when it is made."""
    if hasattr(box, "__enter__"):
        box.__enter__()


def ended(box: Any) -> None:
    """End a sandbox, by whichever way its provider has."""
    if hasattr(box, "__exit__"):
        box.__exit__(None, None, None)
    elif callable(close := getattr(box, "close", None)):
        close()


def answers(box: Any) -> bool:
    """Whether a sandbox still works."""
    if callable(alive := getattr(box, "alive", None)):
        return bool(alive())
    try:
        return bool(box.execute("true", timeout=10).exit_code == 0)
    except Exception:  # each provider has errors of its own for one that is gone
        return False


def cause_of(box: Any) -> Cause:
    """Why a sandbox that doesn't answer is gone, where that is known."""
    return "memory" if getattr(box, "ran_out_of_memory", lambda: False)() else "stopped"
