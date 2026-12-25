"""Brackets that tell a reader nothing. A writer cites as in a footnote, "180 minutes, with 40 places ({e1.minutes},
{e1.places})" or "both are in January ({e1.rows})", and doesn't see that its reader gets "(180, 40)", or no figure at
all."""

from __future__ import annotations

import re
from collections.abc import Collection

from keystone.core.display import figure
from keystone.core.references import BRACED, Resolved, resolve, source_address
from keystone.verify.figures import SENTENCE_END
from keystone.verify.held import Held

_REFS = r"\{[^{}]+\}(?:(?:\s*[,;/]\s*|\s+(?:of|and|to)\s+)\{[^{}]+\})*"
_BRACKETS = re.compile(rf"\s?\(\s*({_REFS})\s*\)")


def _shown(ref: str, held: Held) -> str:
    found = resolve(ref, held.results)
    return figure(found.value, found.unit, held.display) if found is not None else ref


def _is_source(found: Resolved) -> bool:
    """Whether a reader sees a file or an address there, which says where the words before it were read."""
    return found.result.kind == "text" or source_address(found) is not None or (
        found.result.outside and found.path[-1:] in (["url"], ["file"]))


def _says_nothing(ref: str, said: str, held: Held, cited: Collection[str]) -> bool:
    """Whether a sentence so far has what a reference shows: a figure by the same reference, a text by its words. A
    whole list or row shows nothing, and may go when its result is `cited` anyway. A source always stays."""
    found = resolve(ref, held.results)
    if found is None or _is_source(found):
        return False
    if isinstance(found.value, list | dict):
        return found.result.id in cited
    if ref in BRACED.findall(said):
        return True
    words = BRACED.sub(lambda m: _shown(m.group(1), held), said)
    return isinstance(found.value, str) and re.search(
        rf"(?<!\w){re.escape(_shown(ref, held))}(?!\w)", words) is not None


def _in_place(ref: str, said: str, held: Held) -> str:
    """The sentence with the reference where its words stand, so that they are still known to be from that result."""
    words = re.compile(rf"\{{[^{{}}]*\}}|(?<!\w){re.escape(_shown(ref, held))}(?!\w)")
    plain = [m for m in words.finditer(said) if not m.group(0).startswith("{")]
    return f"{said[:plain[-1].start()]}{{{ref}}}{said[plain[-1].end():]}" if plain else said


def _begins(done: str, refs: list[str], held: Held) -> int:
    """Where the sentence before a bracket begins. A text may have a sentence's end in it, as "Re: Trip" has."""
    begins, said = max((m.end() for m in SENTENCE_END.finditer(done)), default=0), done.rstrip("*_`\"”’')")
    return min([begins, *(len(said) - len(words) for ref in refs if said.endswith(words := _shown(ref, held)))])


def without_footnotes(text: str, held: Held, cited: Collection[str] = ()) -> tuple[str, list[str]]:
    """`text` without what its brackets needn't say, and a note on each. Brackets that also say something new keep that.
    `cited`: the results that the rest of the answer cites, so that what they bring, a caveat or a date, is not lost."""
    notes, done, at = [], "", 0
    for match in _BRACKETS.finditer(text):
        done, at = done + text[at:match.start()], match.end()
        refs = BRACED.findall(match.group(1))
        begins = _begins(done, refs, held)
        said = done[begins:]
        new = [ref for ref in refs if not _says_nothing(ref, said, held, cited)]
        if len(new) == len(refs) or (new and re.search(r"\}\s+\w", match.group(1))):  # "2 of 4" is said as a whole
            done += match.group(0)
            continue
        notes.append(f"'{match.group(0).strip()}' tells the reader nothing new: it was taken out")
        for ref in refs:
            if ref not in new and ref not in BRACED.findall(said):
                said = _in_place(ref, said, held)
        kept = f"{match.group(0)[:match.group(0).index('(')]}({', '.join(f'{{{ref}}}' for ref in new)})" if new else ""
        done = done[:begins] + said + kept
    return done + text[at:], notes
