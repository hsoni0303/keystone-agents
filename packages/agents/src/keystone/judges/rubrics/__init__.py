"""Rubrics: one criterion each, as a markdown file with a few settings on top.

    ---
    needs: [evidence]      # what the judge is shown beside the question and the answer: evidence, scope, earlier
    sample: 0.1            # the share of runs it grades (default: `observability.judges.sample`)
    ---
    The answer names a source for every figure.

The file's name is the name of the score."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field, ValidationError

from keystone.core.errors import ConfigError
from keystone.core.strict import Strict

HERE = Path(__file__).parent
BUILT_IN = tuple(sorted(file.stem for file in HERE.glob("*.md")))
_TOP = re.compile(r"\A---\s*\n(?P<top>.*?)\n---\s*\n", re.DOTALL)
NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")

Need = Literal["evidence", "scope", "earlier"]


class Rubric(Strict):
    name: str
    criterion: str = Field(min_length=1)
    needs: list[Need] = Field(default_factory=list)
    sample: float | None = Field(default=None, ge=0, le=1)


APPLIES = ("Where neither the question nor the answer is about what the criterion speaks of, it doesn't apply: that "
           "counts as `met`. Something that belongs in the answer and is left out is no such case.")


def criterion(rule: str, root: Path | None = None) -> Rubric:
    """The rubric of that name or in that file, or the rule itself: what is asked, in plain words."""
    if NAME.fullmatch(rule) or rule.endswith(".md"):
        return rubric(rule, root)
    return Rubric(name="criterion", criterion=f"{rule.strip()}\n{APPLIES}", needs=["evidence", "earlier"])


def rubric(name: str, root: Path | None = None) -> Rubric:
    """A built-in one by its name, or your own by its path from `root`."""
    file = HERE / f"{name}.md" if name in BUILT_IN else (root or Path.cwd()) / name
    if not file.is_file():
        raise ConfigError(f"there is no rubric '{name}'",
                          fix=f"name one of {', '.join(BUILT_IN)}, or a markdown file of your own")
    if not NAME.fullmatch(file.stem):
        raise ConfigError(f"'{file.name}' can't name a score", fix="use small letters, digits and _: concise.md")
    text = file.read_text(encoding="utf-8")
    top = _TOP.match(text)
    try:
        settings = yaml.safe_load(top["top"]) or {} if top else {}
        return Rubric.model_validate({"name": file.stem, "criterion": text[top.end():].strip() if top else text.strip()}
                                     | settings)
    except (yaml.YAMLError, ValidationError, TypeError) as exc:
        raise ConfigError(f"{file} is no rubric: {exc}") from exc
