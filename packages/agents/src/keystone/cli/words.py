"""`keystone words`: what keystone says to people in its own words, to be said in yours."""

from __future__ import annotations

import typer
import yaml

from keystone.cli.check import ProjectOption
from keystone.core.display import Display
from keystone.core.project import load_project
from keystone.core.words import phrases


def words(project: ProjectOption = None) -> None:
    """List every phrase as YAML for a pack's display.yaml (with -p, with the words the project has already)."""
    pack = load_project(project, strict=False).pack if project is not None else None
    own = (pack.display if pack is not None else Display()).words
    known = phrases()
    typer.echo(yaml.safe_dump({"words": {text: own.get(text, text) for text in known}}, allow_unicode=True,
                              sort_keys=False, width=1000), nl=False)
    for text in own.keys() - set(known):
        typer.echo(f"no phrase of keystone: {text}", err=True)
