"""A call knows its own voice when the microphone brings it back."""

import array
import math
import random

from keystone.voice.calls.echo import Echo

RATE = 16_000


def speech(seed: int, seconds: float) -> list[float]:
    """Something as uneven as speech: tones that change ten times a second."""
    dice, wave = random.Random(seed), []
    for _ in range(round(seconds * 10)):
        tones = [(dice.uniform(120, 900), dice.uniform(500, 2500)) for _ in range(4)]
        wave += [sum(a * math.sin(2 * math.pi * f * i / RATE) for f, a in tones) for i in range(RATE // 10)]
    return wave


def sound(wave: list[float], loud: float = 1.0) -> bytes:
    dice = random.Random(9)
    return array.array("h", [round(v * loud + dice.gauss(0, 20)) for v in wave]).tobytes()


def test_its_own_voice_come_back_is_known_and_a_person_is_not() -> None:
    echo, ours, silence = Echo(RATE), speech(1, 2), [0.0] * (RATE // 4)
    assert not echo.comes_back(sound(silence + ours)), "nothing was played yet"
    echo.played(sound(ours))
    for loud in (1.0, 0.1):
        assert echo.comes_back(sound(silence + ours[:RATE // 2], loud)), "with the silence before it"
        assert echo.comes_back(sound(silence + ours[RATE // 2:], loud))
    assert not echo.comes_back(sound(silence + speech(2, 1)))
    assert not echo.comes_back(sound(silence))
