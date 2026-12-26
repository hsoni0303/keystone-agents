"""The sketch kind: a small drawing among the words, as SVG that a model writes. Only shapes and words get through: it
is read as XML and written anew, without scripts, addresses or anything else that loads."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import ClassVar
from xml.etree import ElementTree as Xml

from pydantic import Field

from keystone.artifacts.kinds import ARTIFACT_KINDS, ArtifactError, ArtifactKind, ArtifactSpec, File, Made, file_name
from keystone.artifacts.material import Material
from keystone.core.errors import KeystoneError
from keystone.core.references import BRACED
from keystone.verify.schemas import Code

SVG = "http://www.w3.org/2000/svg"
SHAPES = frozenset({"svg", "g", "path", "rect", "circle", "ellipse", "line", "polyline", "polygon", "text", "tspan",
                    "defs", "marker", "linearGradient", "radialGradient", "stop", "clipPath", "use", "title", "desc"})
_LOADS = re.compile(r"url\(\s*+[\"']?+(?!#)|@import|javascript:|expression\(|\\", re.IGNORECASE)
_BOX = re.compile(r"\s*[\d.-]+[\s,]+[\d.-]+[\s,]+(?P<w>[\d.]+)[\s,]+(?P<h>[\d.]+)\s*")


def read(source: str) -> Xml.Element:
    """The drawing as a tree that holds shapes and words only. Raises what is wrong with it."""
    if "<!" in source or "<?" in source:
        raise ArtifactError("a drawing is one <svg> element and nothing before it")
    try:
        root = Xml.fromstring(source.strip())  # noqa: S314 - nothing in it can declare an entity: no `<!` gets here
    except Xml.ParseError as exc:
        raise ArtifactError(f"this is no valid SVG: {exc}",
                            fix="close every element and quote every attribute") from exc
    for one in root.iter():
        one.tag = one.tag.removeprefix(f"{{{SVG}}}")
        if one.tag not in SHAPES:
            raise ArtifactError(f"<{one.tag}> can't be used", fix=f"draw with {', '.join(sorted(SHAPES))}")
        for name, value in list(one.attrib.items()):
            plain = name.rpartition("}")[2].lower()
            if plain.startswith("on") or _LOADS.search(value) or (plain == "href" and not value.startswith("#")):
                raise ArtifactError(f"{plain} on <{one.tag}> leads out of the drawing", fix="leave it out")
    box = _BOX.fullmatch(root.get("viewBox", ""))
    if root.tag != "svg" or box is None or not (float(box["w"]) and float(box["h"])):
        raise ArtifactError("a drawing begins with <svg viewBox=\"0 0 width height\">")
    return root


def _words(root: Xml.Element) -> Iterator[str]:
    yield from (" ".join(text.split()) for one in root.iter() for text in (one.text, one.tail) if text and text.strip())


def _filled(text: str | None, material: Material) -> str | None:
    return BRACED.sub(lambda ref: material.text(ref.group()), text) if text else text


class SketchSpec(ArtifactSpec):
    title: str = Field(description="what it shows, in a few words")
    svg: Code = Field(description="the drawing: one <svg viewBox=\"0 0 680 …\"> element")

    def problems(self, material: Material) -> Iterator[tuple[str, str]]:
        try:
            root = read(self.svg)
        except ArtifactError as exc:
            yield "svg", exc.advice
            return
        for text in _words(root):
            for ref in BRACED.findall(text):
                try:
                    material.found(ref)
                except KeystoneError as exc:
                    yield "svg", exc.advice
            for typed, why in material.typed(BRACED.sub("", text)):
                yield "svg", f"'{typed.text}' in “{text[:60]}” is typed: {why}. Cite it as {{ref}}, or leave it out"


@ARTIFACT_KINDS.register("sketch")
class SketchKind(ArtifactKind):
    name = "sketch"
    about = ("a small free drawing (.svg) that explains: how something looks, is laid out or fits together, where "
             "boxes and lines do not say it. It needs no held data")
    guide: ClassVar[str] = """\
Draw one idea, simply, for somebody who reads it beside a few lines of text.
- viewBox 0 0 680 and as high as it needs, on a white ground. Keep 20 free on every side.
- Work out the places before you write: words don't touch a line, a shape's edge or other words. A letter \
is about 0.55 of its font-size wide; font-size 15 for names, 13 for the rest, font-family sans-serif, \
text-anchor="middle" in a shape.
- Few colours, each with one meaning; lines 1.5 thick; plain shapes, no shadows. Arrows with a <marker>.
- Label the things themselves, in a word or two, and leave explanations to the text. A figure is its reference, \
{q1.total}."""
    spec = SketchSpec
    in_chat = True
    from_data = False

    def make(self, spec: SketchSpec, material: Material) -> Made:
        root = read(spec.svg)
        for one in root.iter():
            one.text, one.tail = (_filled(text, material) for text in (one.text, one.tail))
        root.set("xmlns", SVG)
        for name in [n for n in root.attrib if n in ("width", "height")]:
            del root.attrib[name]
        return Made(spec.title, [File(file_name(spec.title, "svg"), Xml.tostring(root, encoding="utf-8"))],
                    {"shapes": sum(1 for _ in root.iter()) - 1})
