# keystone-agents

A Python library for agents whose answers can be checked. The model chooses what to look up and refers to
tool results and calculations by name. Keystone fills in the figures, checks them and tracks their sources.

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
if reply.doubts:
    print(reply.doubts)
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

## Check an example

From the repository root, install the library example's file tools and validate its evaluation cases without calling a model.

```bash
pip install -e ".[artifacts]"
keystone eval check examples/library/library_evals/cases.yaml -p examples/library
```

With the model settings above, run one case that checks the total loans across all branches against the library data.

```bash
keystone eval run examples/library/library_evals/cases.yaml -p examples/library --only loans-of-all-branches
```

Omit `--only loans-of-all-branches` to run the full [library evaluation](examples/library/library_evals/cases.yaml).
The [evaluation guide](documentation/evals.md) explains how to read the results and write your own cases.

## Limits

A figure can match its source and still answer the wrong question. For example, an agent might select last year's
loans when you asked for this year's. Keystone can return an answer with unresolved issues after retries.
Check `reply.doubts` for reader-facing warnings and `reply.flags` for details when debugging.

Settings may still change. Gmail, Google Calendar, Microsoft 365, Telegram and Langfuse have yet to be tried with real accounts.

## Licence

[Apache 2.0](LICENSE)
