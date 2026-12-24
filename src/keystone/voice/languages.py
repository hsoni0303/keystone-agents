"""Languages by their codes: what they are called, and which one a text is in. Names and scripts are those of Unicode's
CLDR, through Babel."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from functools import cache
from typing import Any

from keystone.core.errors import require_extra

ENGLISH = "en"
COMMON = {
    "en": "the and of to in is that for it was on with are as by a an be or this from at you they not have "
          "can how what which when who where many much do does did were there",
    "de": "der die und das ist nicht ein eine einen zu den dem des mit von im auf für sind es sich auch "
          "werden wurde oder als bei aus wie sie er ich viele viel was welche wann wer wo haben hat gibt",
    "fr": "le la les des et est une un dans que qui pour du sur pas au aux en il ils elle ce cette l d qu c "
          "n s sont ou plus par avec combien quel quelle quels quand où quoi ont été a",
    "es": "el la de que y en los del las una un por con para es más se su como al lo son o fue pero cuántos "
          "cuántas cuál qué cuándo dónde quién hay han está",
    "it": "il di che è la per un in non sono della con le si gli quanti quante quale cosa quando dove chi "
          "hanno ci",
    "pt": "o de que e do da em um uma para não os as com é quantos quantas qual quando onde quem foram há",
    "nl": "de het een en van is dat niet op te in zijn met voor er hoeveel welke wat wanneer wie waar "
          "hebben heeft",
    "sv": "och är det en att på som till av inte har med den i hur många vilka när var vem finns",
    "da": "og er det en at på der til af som ikke har med den hvor mange hvilke hvornår hvem hvad var",
    "no": "og er det en at på som til av ikke har med den jeg hvor mange hvilke når hvem hva var",
    "fi": "ja on ei se että oli ovat mutta myös kun joka hän kuinka monta mikä milloin missä kuka oliko",
    "pl": "i w na się nie że jest do to z są o jak przez ile które kiedy gdzie kto było ma",
    "cs": "a je se na v že to s z do ale jsou které podle kolik kdy kde kdo bylo má",
    "hu": "a az és hogy nem egy is volt van meg de csak hány melyik mikor hol ki",
    "ro": "și de în la a cu pe că este nu o din care sunt câte câți când unde cine au",
    "tr": "ve bir bu için ile da de çok olarak daha olan gibi kaç hangi ne zaman nerede kim var mı",
    "id": "yang dan di dari untuk dengan ini itu tidak dalam pada adalah berapa apa kapan mana siapa ada",
    "vi": "và của là có không được trong cho một người các với bao nhiêu nào khi đâu ai mấy",
    "ru": "и в на не что с по это как из для был о к сколько какие какой когда где кто было есть",
    "uk": "і в на не що з до це як та для є у від скільки які який коли де хто було",
    "bg": "и на да се в за от са по не като който че е колко кои кога къде кой беше има",
}
"""Words that nearly every sentence or question of a language has, for the languages that share a script with others."""
WEIGHT = {word: 1 / n for word, n in Counter(w for words in COMMON.values() for w in words.split()).items()}
"""What a word says of the language: less, the more of them have it."""


@cache
def locale(code: str) -> Any:
    """Babel's locale of a language code; a `ValueError` for one there isn't."""
    core = require_extra("babel", "voice")
    try:
        return core.Locale.parse(code.replace("-", "_"))
    except (core.UnknownLocaleError, ValueError) as exc:
        raise ValueError(f"'{code}' is no language code: write it as en, de or pt-BR") from exc


def name_of(code: str) -> str:
    """The language's English name, the one speech models are told."""
    found = locale(code)
    return str(locale(ENGLISH).languages.get(found.language, found.language))


def code_of(name: str) -> str | None:
    """The code of a language by its English name."""
    return _codes().get(name.strip().casefold())


@cache
def _codes() -> dict[str, str]:
    known = list(locale(ENGLISH).languages.items())
    return {str(name).casefold(): code for code, name in reversed(known) if "_" not in code}


@cache
def _script(code: str) -> str:
    """The script a language is written in, as Unicode names its letters."""
    found = locale(code)
    likely = require_extra("babel.core", "voice").get_global("likely_subtags").get(found.language, "")
    script = found.script or next((part for part in likely.split("_") if len(part) == 4), "Latn")
    return {"Jpan": "HIRAGANA", "Kore": "HANGUL", "Hans": "CJK", "Hant": "CJK", "Latn": "LATIN"}.get(
        script, str(locale(ENGLISH).scripts.get(script, script)).upper())


def _letters(text: str) -> Counter[str]:
    found = Counter(unicodedata.name(c, "").split(" ")[0] for c in text if c.isalpha())
    if found["HIRAGANA"] or found["KATAKANA"]:  # Japanese has Chinese characters too
        found["HIRAGANA"] += found.pop("KATAKANA", 0) + found.pop("CJK", 0)
    return found


def language_of(text: str, among: Sequence[str] = ()) -> str:
    """The code of the language a text is in, of those in `among` (none given: of the ones that are known here). Where
    nothing tells, the first of them."""
    if len(among) == 1:
        return among[0]
    candidates = list(among) or [ENGLISH, *COMMON, "hi", "ar", "he", "el", "ja", "ko", "zh", "th", "bn", "ta", "te"]
    letters = _letters(text)
    script = letters.most_common(1)[0][0] if letters else ""
    written = [code for code in candidates if _script(code) == script]
    if not written:
        return candidates[0]
    words = Counter(re.findall(r"[^\W\d_]+", text.casefold()))

    def has(code: str) -> float:
        return sum(words[w] * WEIGHT[w] for w in COMMON.get(locale(code).language, "").split())

    return max(written, key=has)
