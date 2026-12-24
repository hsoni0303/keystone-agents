# keystone-agents

A Python library for agents whose answers can be checked. The model decides what to look up and what to say. It never
types a figure: it says which held result belongs where, and code writes the number, checks it and remembers its source.

It stands on [LangChain](https://docs.langchain.com/oss/python/langchain/overview),
[LangGraph](https://docs.langchain.com/oss/python/langgraph/overview) and
[Deep Agents](https://docs.langchain.com/oss/python/deepagents/overview), and works with any chat model that calls
tools, one on your own machine too.

```python
from keystone.agents import Keystone
from keystone.core.specs import Worker


def loans_by_branch(year: int) -> list[dict]:
    """Books each branch of the library lent in a year."""
    return [{"branch": "Harbour", "loans": 41208}, {"branch": "Old Town", "loans": 38950},
            {"branch": "Station", "loans": 12077}]


librarian = Worker(name="librarian", description="Knows the figures of the library.", tools=[loans_by_branch],
                   report="text")
ks = Keystone([librarian], models={"main": {"base_url": "http://localhost:8000/v1", "model": "Qwen/Qwen3-32B",
                                            "api_key": "none"}})

reply = ks.ask_sync("Which branch lent the most books in 2026, and what was its share of all loans?")
print(reply.text)
print(reply.figures)
```

```text
**Harbour** was the top-lending branch in 2026.

- Harbour loans: 41,208
- All branches combined: 92,235 loans (Harbour 41,208 + Old Town 38,950 + Station 12,077)
- **Harbour's share of all loans: 44.7%**

{'p1[0].loans': '41,208', 'c2.value': '92,235', 'p1[1].loans': '38,950', 'p1[2].loans': '12,077', 'c1.value': '44.7%'}
```

`p1` is what the function returned and `c1` a calculation, both held for as long as the chat. The model wrote neither
41,208 nor 44.7%. (An answer of `qwen3.8-flash-next`, shortened; yours will be worded differently.)

## What is in it

The first two are always there. The rest is off until you switch it on.

| | |
|---|---|
| **Agents** | one agent, or teams of them, in YAML or Python; plans, deep research, the same work for each row of a list |
| **Answers** | figures by reference, stated comparisons checked, sources, what could not be found |
| **What they can reach** | your functions, MCP servers, the web, folders of documents, attached files, each person's mail and calendar |
| **What they can do** | run code in a sandbox, use a computer of their own, make charts, reports, workbooks, slides and small web apps |
| **People stay in charge** | approvals, standing rules, requests somebody else decides on, spending limits |
| **Over time** | memory people can see and delete, agents that run on a schedule, channels, to-do lists, a morning brief |
| **For your app** | an HTTP server that speaks [AG-UI](https://docs.ag-ui.com), voice and live calls, Telegram, [A2A](https://a2a-protocol.org). It brings no web page: you build that |
| **In production** | Postgres, several servers, runs that go on after a restart, traces, metrics, test questions with checked answers |

Each part can be ours, LangChain's or Deep Agents', or your own:
[how to swap them](documentation/ours-or-yours.md).

## Install

You need Python 3.12 or newer. It is not on PyPI yet, so install it from a checkout:

```bash
pip install -e .                 # agents, teams, tools, checks
pip install -e ".[server]"       # each further part is an extra
```

## Where to go from here

- [Getting started](documentation/getting-started.md): a first agent, then the same as a project.
- [One use case from start to finish](documentation/from-start-to-finish.md): the front desk of a small theatre, from
  its data to a server.
- [The guide](documentation/README.md): a page for each part, and [every setting](documentation/configuration-reference.md).
- [`examples/`](examples): nine projects to run. The top of each `keystone.yaml` says what to try.

```bash
export KEYSTONE_MODEL_BASE_URL=http://localhost:8000/v1 KEYSTONE_MODEL=Qwen/Qwen3-32B
keystone ask -p examples/shop "Which store had the most revenue this week, and what did customers complain about?"
```

## How far it is

It is new, and settings may still change. Thousands of tests run without a model, and a set of live tests asks a real
one, so far mostly one open model of middling size. Not tried yet with real accounts: Gmail, Google Calendar,
Microsoft 365, Telegram and Langfuse; their tests use stand-ins. A code check can tell that a figure is the one that was
looked up, but not that it was the right one to look up. Read answers that matter.

## Working on it

```bash
pip install -e ".[all]" --group dev       # pip 25.1 or newer
pytest -m "not live and not docker"       # needs no model and no Docker
ruff check src tests && mypy && lint-imports
```

`pytest -m live` asks the model at `KEYSTONE_LIVE_BASE_URL`.

## Licence

[Apache 2.0](LICENSE)
