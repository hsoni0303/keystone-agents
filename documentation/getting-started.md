# Getting started

In a few minutes you have an agent that answers a question, first in Python and then as a project you can serve. You need Python 3.12 or newer, and a model.

## Install

keystone is not on PyPI yet: install it from a checkout. Take only the extras you use.

```bash
pip install -e packages/core -e packages/verify -e packages/computer -e packages/agents   # agents, teams, tools, checks
pip install -e packages/voice -e "packages/agents[server,mcp,files]"                      # then some extras
pip install -e packages/voice -e "packages/agents[all]"                                   # or everything built so far
```

| Extra | Adds |
|---|---|
| `web` | Reading web pages (`fetch_page`) |
| `files` | Reading PDF, Word, Excel, CSV and PowerPoint |
| `mcp` | Tools from MCP servers |
| `mcp-server` | Making an MCP server from an OpenAPI contract |
| `sandbox` | Data tasks: code a model writes, run in a container (needs Docker or Podman, and `keystone sandbox build` once) |
| `artifacts` | Files agents make: charts, reports, workbooks, slides |
| `server` | Serving agents over HTTP |
| `storage` | Keeping chats and runs in Postgres |
| `a2a` | Offering agents to other systems, and using theirs |
| `connectors` | Mail and calendar of each person |
| `languages` | Names of months and days in other languages than English |
| `voice` | Spoken questions, answers read aloud, live calls |
| `chat-apps` | Talking to agents from Telegram |
| `observability` | Traces, metrics for Prometheus |

An agent's own [computer](computer.md) needs no extra, only Docker, Podman or a server of yours.

## A model

Any LangChain chat model that calls tools. One on your own machine, with vLLM for example:

```bash
vllm serve Qwen/Qwen3-32B --enable-auto-tool-choice --tool-call-parser hermes
```

keystone needs to know how much the model reads at once, to clear old results in time. It asks the model's server, or takes what LangChain knows of a hosted model. If neither says, it assumes 32,768 tokens and warns you in the log: then set `context_tokens` for that model.

## A first agent

```python
from keystone.agents import Keystone
from keystone.core.specs import Worker

helper = Worker(name="helper", description="Answers questions that need arithmetic.", tools=["calculator"])
ks = Keystone([helper], models={"main": {"base_url": "http://localhost:8000/v1", "model": "Qwen/Qwen3-32B",
                                         "api_key": "none"}})

reply = ks.ask_sync("What is 17% of 2,340?")
print(reply.text)
```

In a program that keeps running, use `await ks.ask(...)`. The reply also has `figures` (each with its source), `doubts` (what is not certain about the answer, as it also stands under its text), `flags` (the same for a developer: which check found what, and what the model was told) and `waiting` (a question or an approval the run waits for; answer it with `ks.resume(answer, thread_id=...)`, or with `{id: answer}` by the keys of `interrupts` when it waits for several).

`ks.compile("helper")` gives the LangGraph graph itself.

## The same as a project

`keystone init` writes a small one that works: an agent, a tool in Python and two test questions, for you to change.

```bash
keystone init garden --model Qwen/Qwen3-32B --base-url http://localhost:8000/v1
cd garden
keystone ask "Which plots are free?"
```

Or write it yourself, as `keystone.yaml`:

```yaml
version: 1
models:
  main: {base_url: http://localhost:8000/v1, model: Qwen/Qwen3-32B, api_key: none}
agents:
  helper:
    kind: worker
    description: Answers questions that need arithmetic.
    tools: [calculator]
entry: [helper]
```

```bash
keystone check       # every problem at once, with its file, line and fix
keystone ask "What is 17% of 2,340?"
keystone dev         # talk to it in the terminal; your edits count from the next question on
keystone serve       # serve it over HTTP, for a web page or app; `--port 8080` where a model server has port 8000
keystone settings    # every setting there is
```

Each takes `-p <folder or file>` when you are not in the project's folder.

## Examples to run

| Example | Shows |
|---|---|
| `examples/theatre` | one use case built [from start to finish](from-start-to-finish.md): data, documents, a team, a refund a manager approves, test questions |
| `examples/shop` | a team over a small shop's data, and an MCP server made from an API |
| `examples/library` | files agents make, requests, memory, standing agents, channels, to-do lists, standing rules |
| `examples/museum` | searching folders of documents |
| `examples/documents` | questions about attached files |
| `examples/research` | web search |
| `examples/rota` | a volunteer rota solved by a data task |
| `examples/errands` | an agent with a computer of its own |
| `examples/school` | each person's mail and calendar: read, and drafts only the person sends |

They read the model from `KEYSTONE_MODEL_BASE_URL` and `KEYSTONE_MODEL`. The comments at the top of each `keystone.yaml` say what to try.

Next: [One use case from start to finish](from-start-to-finish.md), or [your first team](first-team.md).
