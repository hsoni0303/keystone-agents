"""The `keystone` command: begin a project, check it, list every setting and every phrase it says by itself, ask a
question, talk to the project in the terminal while you edit it, serve it over AG-UI, serve an HTTP API as an MCP
server or accept what the tools of another say about themselves, build the sandbox image, keep its database's tables
and its collections of documents up to date, have its answers graded, run its evals, let an agent learn from them, or
roll back an agent edited while the app ran."""

from __future__ import annotations

import typer

from keystone.cli import ask, check, dev, init, judges, migrate, serve, settings, words
from keystone.cli.agents import agents
from keystone.cli.evals import evals
from keystone.cli.improve import improve
from keystone.cli.knowledge import knowledge
from keystone.cli.mcp import mcp
from keystone.cli.sandbox import computer, sandbox

app = typer.Typer(name="keystone", help="Agent teams with checked answers.", no_args_is_help=True,
                  add_completion=False)
app.command("init")(init.init)
app.command("check")(check.check)
app.command("settings")(settings.settings)
app.command("words")(words.words)
app.command("ask")(ask.ask)
app.command("dev")(dev.dev)
app.command("serve")(serve.serve)
app.command("migrate")(migrate.migrate)
app.command("judges")(judges.judges)
app.add_typer(mcp, name="mcp")
app.add_typer(sandbox, name="sandbox")
app.add_typer(computer, name="computer")
app.add_typer(knowledge, name="knowledge")
app.add_typer(agents, name="agents")
app.add_typer(evals, name="eval")
app.add_typer(improve, name="improve")


def main() -> None:
    app()


__all__ = ["app", "main"]
