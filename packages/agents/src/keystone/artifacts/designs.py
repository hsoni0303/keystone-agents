"""The design kind: a poster, an invitation, a slide, a logo, a screen of an app: anything that is looked at. A model
writes each sheet as HTML and CSS, without code in it. The browser that tries small web apps draws it as pictures and a
PDF, and says what runs out of a sheet or can't be read there. Off until a project names it:

```yaml
artifacts:
  browser: docker             # needed: it draws the sheets (`keystone computer build`)
  kinds:
    design: {enabled: true}
```
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from html import escape
from typing import ClassVar, Literal

from pydantic import Field

from keystone.artifacts import markup
from keystone.artifacts.kinds import ARTIFACT_KINDS, ArtifactError, ArtifactKind, ArtifactSpec, File, Made, file_name
from keystone.artifacts.material import Material
from keystone.artifacts.pages import NOTHING_OUT, policy
from keystone.computer.pages import Drawn
from keystone.core.errors import KeystoneError
from keystone.core.references import BRACED
from keystone.verify.protocols import Grading, Issue
from keystone.verify.schemas import Code

SIZES = {"a4": (794, 1123), "a4_wide": (1123, 794), "a3": (1123, 1587), "letter": (816, 1056), "square": (1080, 1080),
         "story": (1080, 1920), "wide": (1920, 1080), "card": (1050, 600), "phone": (390, 844), "website": (1440, 0)}
"""Width and height of a sheet in CSS pixels; 0: as high as what is on it."""
MOST_SAID = 6
_IS_SHEET = re.compile(r"\s*<section\b[^>]*\bclass=[\"'](?:[^\"']*\s)?sheet[\s\"']", re.IGNORECASE)
"""A sheet whose writer gave it the section it stands in: a second one around it would be drawn as a sheet too."""

Size = Literal["a4", "a4_wide", "a3", "letter", "square", "story", "wide", "card", "phone", "website"]


class DesignSpec(ArtifactSpec):
    title: str = Field(description="what it is, in a few words: the name of the file")
    size: Size = Field(description=(
        "of each sheet: a4, a4_wide, a3, letter: paper; square, story: social posts; wide: a slide or a banner; card: "
        "an invitation or a business card; phone: a screen of an app; website: a page as wide as a desktop and as high "
        "as it needs. In CSS pixels: " + ", ".join(f"{k} {w}×{h or 'free'}" for k, (w, h) in SIZES.items())))
    sheets: list[Code] = Field(min_length=1, max_length=12, description=(
        "the HTML of each sheet, inline <svg> included; no scripts, no <style>"))
    styles: Code = Field(description="the CSS of all sheets. Each sheet is a <section class=\"sheet\">")
    caveats: list[str] = Field(default_factory=list, description="what whoever asked must know about it")

    def problems(self, material: Material) -> Iterator[tuple[str, str]]:
        yield from (("styles", why) for why in markup.in_styles(self.styles))
        for n, sheet in enumerate(self.sheets):
            read = markup.Body(sheet)
            yield from ((f"sheets[{n}]", why) for why in read.wrong)
            for text in read.texts:
                for ref in BRACED.findall(text):
                    try:
                        material.found(ref)
                    except KeystoneError as exc:
                        yield f"sheets[{n}]", exc.advice
                for typed, why in material.typed(BRACED.sub("", text)):
                    yield f"sheets[{n}]", (f"'{typed.text}' in “{text[:60]}” is typed: {why}. Cite it as {{ref}}, or "
                                           "leave it out")


GUIDE = """\
You are the designer: decide on one idea for this piece, from its own subject, before you write any code, and let \
everything serve it. Whoever sees it should know at a glance what it is and what matters most.
- Order: one thing leads, by size and by the room around it. Then two or three levels, clearly apart. Leave space.
- Type: two families at most, big differences in size and weight, short lines. There are Noto Sans, Noto Serif, \
C059, P052, URW Gothic, Nimbus Sans Narrow, Z003 and Liberation Mono here, and nothing can be loaded.
- Colour: a ground, an ink and one or two strong colours that belong to the subject; words stand out from what is \
behind them. var(--accent) and var(--c1) to var(--c8) are the house's own: use them where the house speaks.
- Pictures are drawn: flat shapes, patterns, silhouettes and symbols as inline SVG, made with care and large enough to \
carry the sheet. There are no photos, and no grey box stands in for one.
- Avoid what every template does: a gradient behind centred text, rows of equal rounded cards, emoji as icons.
- Set sizes in px. Everything stays inside its sheet; a sheet cuts off what runs out of it. Give what bleeds off the \
edge on purpose the class "bleed".
Words are the piece's own: no filler text, nothing invented as a fact, such as a date, a price, a name or a quote. \
No weekday beside a date unless you were given it or its year. A figure from a held result is written as \
its reference, {q1.total}.
To correct `sheets` or `styles` with edit_report, send only what changes in it."""


@ARTIFACT_KINDS.register("design")
class DesignKind(ArtifactKind):
    name = "design"
    about = ("anything designed to be looked at, as pictures (.png) and a PDF: a poster, flyer, invitation, menu, "
             "certificate, social post, banner, logo, brochure, a deck drawn freely, or how a website or a screen of "
             "an app would look. It needs no held data. Not for a chart, nor for a page somebody is to use")
    guide: ClassVar[str] = GUIDE
    spec = DesignSpec
    opt_in = True
    from_data = False

    def make(self, spec: DesignSpec, material: Material) -> Made:
        width, height = SIZES[spec.size]
        return Made(spec.title, [File(file_name(spec.title, "html"), page_of(spec, material).encode())],
                    {"sheets": len(spec.sheets), "size": f"{width} × {height or 'free'}"},
                    notes=[material.text(c) for c in spec.caveats])

    async def tried(self, spec: DesignSpec, material: Material) -> Grading:
        drawn = await _drawn(spec, material, only_look=True)
        return Grading(unmet=[Issue("artifact", "sheets", why) for why in drawn.wrong[:MOST_SAID]])

    async def finished(self, made: Made, spec: DesignSpec, material: Material) -> Made:
        drawn = await _drawn(spec, material)
        several = len(drawn.pictures) > 1
        pictures = [File(file_name(spec.title, "png", n if several else None), data)
                    for n, data in enumerate(drawn.pictures, 1)]
        made.files = [*pictures, File(file_name(spec.title, "pdf"), drawn.pdf), *made.files]
        return made


async def _drawn(spec: DesignSpec, material: Material, *, only_look: bool = False) -> Drawn:
    if material.browser is None:
        raise ArtifactError("nothing here can draw a design", fix="set artifacts.browser: docker")
    return await material.browser.draw(page_of(spec, material), *SIZES[spec.size], only_look=only_look)


def page_of(spec: DesignSpec, material: Material) -> str:
    """The sheets as one page that loads nothing and runs nothing. Held figures stand in it as they read."""
    width, height = SIZES[spec.size]
    colors = "".join(f"--c{n}:{color};" for n, color in enumerate(material.theme.palette, 1))
    size = f"width:{width}px;" + (f"height:{height}px;" if height else "")
    sheets = "".join(sheet if _IS_SHEET.match(sheet) else f'<section class="sheet">{sheet}</section>'
                     for sheet in (_filled(sheet, material) for sheet in spec.sheets))
    return (f'<!doctype html><html lang="{escape(material.language)}"><head><meta charset="utf-8">'
            f'<meta http-equiv="Content-Security-Policy" content="{policy(NOTHING_OUT)}"><title>{escape(spec.title)}'
            f"</title><style>:root{{--accent:{material.theme.accent};{colors}}}"
            "*,*::before,*::after{box-sizing:border-box}"
            "body{margin:0;background:#fff;font-family:'Noto Sans',sans-serif}"
            f"@page{{margin:0}}\n{spec.styles}\n.sheet{{position:relative;overflow:hidden;break-after:page;{size}}}"
            f".sheet:last-child{{break-after:auto}}</style></head><body>{sheets}</body></html>")


def _filled(sheet: str, material: Material) -> str:
    return BRACED.sub(lambda found: escape(material.text(found.group())), sheet)
