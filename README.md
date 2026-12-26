# Keystone Agents

**One Python library for building AI agents: teams and swarms, bots that work together, scheduled work, browser and
computer use, coding, voice, files, and answers people can check.**

Building agents for real use means solving the same problems each time: coordinating several agents, memory,
approvals, long-running work, cost, and answers that can be trusted. Keystone puts working approaches to these in one
place. Use the parts you need, swap in your own, or build on top of it.

It stands on [LangChain](https://docs.langchain.com/oss/python/langchain/overview),
[LangGraph](https://docs.langchain.com/oss/python/langgraph/overview) and
[Deep Agents](https://docs.langchain.com/oss/python/deepagents/overview), and works with any LangChain chat model that
calls tools, including one on your own machine.

**Built and tested with open models only.** Development and testing used open models and no Claude or GPT
API: `qwen3.8-flash-next` for the agents, Qwen3-ASR to hear and Qwen3-TTS to speak
([which model for what](documentation/models.md)). The defaults are tuned for my own use cases, so expect to adjust some of them for yours.

> **Status: alpha.** Settings may still change. [Limits](#limits) says what is not proven yet.

[See it](#see-it) · [Features](#features) · [Quick start](#quick-start) · [A team in YAML](#a-team-in-yaml) ·
[Checked answers](#how-answers-are-checked) · [Examples](#examples) · [Documentation](documentation/README.md)

## See it

![The film: a team of agents at work, a swarm, bots that work together, scheduled work, and the rest](https://raw.githubusercontent.com/hsoni0303/keystone-travel-demo/main/docs/film.webp)

Filmed in the running demo; only the waits are cut. [The same with sound](https://github.com/hsoni0303/keystone-travel-demo/raw/main/docs/film.mp4) (3:53, 10 MB to download).

![A question to the travel desk: the answer in the chat, and the table behind it on the board](documentation/images/chat.png)

| To try it | |
|---|---|
| **[keystone-travel-demo](https://github.com/hsoni0303/keystone-travel-demo)** | The desk of a made-up travel agency: a whole project with almost everything on this page, and a tutorial that builds it step by step |
| **[keystone-frontend](https://github.com/hsoni0303/keystone-frontend)** | The page in the picture. Give it your server's address and it shows what your project can do. Take all of it, or only the parts you want |

## You have a platform already?

Then you bring two things: an **MCP server** for your backend, and **prompts** that say what your people do.

```yaml
mcp:
  backend: {url: "https://platform.example/mcp", trusted: true}
agents:
  desk:
    kind: worker
    description: Looks after customers - orders, deliveries, refunds.
    prompt: You work at the service desk of a mail-order shop. Answer in two to four plain sentences.
    mcp: {server: backend}
entry: [desk]
```

`keystone serve` runs it, and [keystone-frontend](https://github.com/hsoni0303/keystone-frontend) is the page for it.
Everything below is switched on in the same file, and an agent gets only the tools you name.
[The tutorial](https://github.com/hsoni0303/keystone-travel-demo/blob/main/TUTORIAL.md) goes this way step by step.

## Features

Teams of agents and checked answers are the core. Most of the rest is off until you switch it on.

### Agents

| | |
|---|---|
| **[Multi-agent teams](documentation/first-team.md)** | A lead plans, gives work to members in parallel and writes the answer. [Teams can nest](documentation/multiple-leads-and-nesting.md), and members can [ask each other, share notes and see a task board](documentation/working-together.md) |
| **[Swarm](documentation/workflows.md)** | The same work for many things at once, such as reading a hundred letters. The lead writes it down once, code gives each helper one piece, and you see how far each one is |
| **[Bots](documentation/own-agents.md)** | People describe one in their own words and it is there, with a chat, tools and memory of its own. Bots work by themselves, ask each other and share group chats |
| **[Personal assistant](documentation/assistant.md)** | One lasting chat that gets things done: it works in the background, hands work to other agents, and comes back with the result |
| **[Scheduled work](documentation/standing-agents.md)** | "Every Friday at four, tell me where each trip stands." Runs at set times, or when a figure, a list or a mailbox changes, and tells you only when there is something to tell |
| **[Coding agent](documentation/sandboxes.md)** | Writes Python for what no tool covers and runs it in a container without a network. Agents can also have [file and shell tools](documentation/configuration-reference.md) in a sandbox |
| **[Browser and computer use](documentation/computer.md)** | An agent gets its own browser, terminal and screen. You can watch it live, take over and hand it back |
| **[Voice agents](documentation/voice.md)** | Spoken questions, answers read aloud, and [live calls](documentation/live-calls.md) you can interrupt |
| **[Deep research](documentation/research.md)** | Several rounds over the web, your documents or your own tools, with each finding traced to its source |

### What they work with

| | |
|---|---|
| **[Artifacts](documentation/artifacts.md)** | Charts, [diagrams](documentation/diagrams.md), posters and other designs, PDF and Word reports, Excel workbooks, slides, exports and [small web apps](documentation/apps.md) |
| **[Document search (RAG)](documentation/rag.md)** | Folders of PDF, Office, HTML and text files, searched by words and meaning, cited by document and page |
| **[Tools](documentation/tools.md)** | Your Python functions, any LangChain tool, MCP servers, web search, and an MCP server made from your API |
| **[Mail and calendar](documentation/connectors.md)** | Each person's own accounts. Agents read and draft; only the person sends |
| **[Memory](documentation/memory.md)** and **[skills](documentation/skills.md)** | What agents remember about people, who can see and delete it, and how they like work done |
| **[Other agents (A2A)](documentation/a2a.md)** | Offer your agents to other systems, and use theirs as members of your team |

### Control and production

| | |
|---|---|
| **Approvals** | Tools marked as writing wait for a yes. People can set [standing rules](documentation/rules.md), and [requests](documentation/requests.md) can go to somebody else to decide |
| **[Limits](documentation/bounds-and-aim.md)** | Cost, tokens, time and calls, for a question or a person's day |
| **[Server](documentation/server-and-ui.md)** | HTTP and [AG-UI](https://docs.ag-ui.com), for CopilotKit, assistant-ui or your own page. [Telegram](documentation/chat-apps.md) too |
| **[Storage](documentation/storage.md)** | Postgres, several servers, and runs that continue after a restart |
| **[Evals](documentation/evals.md)** | Test questions checked by code, comparisons of two versions, and [lessons](documentation/improve.md) kept only when they help |
| **[Observability](documentation/observability.md)** | OpenTelemetry traces, Prometheus metrics, logs, feedback and judges |

There is more for apps with many users, such as [channels](documentation/channels.md),
[to-do lists](documentation/todos.md), [notes](documentation/notes.md) and a
[morning brief](documentation/brief.md): see [the guide](documentation/README.md).

## Quick start

You need Python 3.12 or newer and a chat model that calls tools. Keystone is not on PyPI yet, so install it from a
checkout:

```bash
git clone https://github.com/hsoni0303/keystone-agents.git
cd keystone-agents
pip install -e packages/core -e packages/verify -e packages/computer -e packages/agents
```

Give an agent a function and ask it something. Change `base_url`, `model` and `api_key` to those of your model:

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
print(reply.figures)    # each figure and the result it came from
if reply.doubts:        # what could not be confirmed
    print(reply.doubts)
```

```text
**Harbour** was the top-lending branch in 2026.

- Harbour loans: 41,208
- All branches combined: 92,235 loans (Harbour 41,208 + Old Town 38,950 + Station 12,077)
- **Harbour's share of all loans: 44.7%**

{'p1[0].loans': '41,208', 'c2.value': '92,235', 'p1[1].loans': '38,950', 'p1[2].loans': '12,077', 'c1.value': '44.7%'}
```

`p1` is what the function returned and `c1` a calculation. The model wrote neither 41,208 nor 44.7%. (An answer of
`qwen3.8-flash-next`, shortened; yours will be worded differently.)

Or start with a small project of your own:

```bash
keystone init garden --model Qwen/Qwen3-32B --base-url http://localhost:8000/v1
keystone ask -p garden "Which plots are free?"
```

`keystone dev` talks to your agents in the terminal, and `keystone serve` puts them behind HTTP.

## A team in YAML

The same agents can be written in Python or in a `keystone.yaml`:

```yaml
version: 1
models:
  main: {base_url: http://localhost:8000/v1, model: Qwen/Qwen3-32B, api_key: none}

tools:
  sales: {import: "shop_tools:sales"}          # your own Python functions
  tickets: {import: "shop_tools:tickets"}

agents:
  lead:
    kind: orchestrator
    description: Answers questions about the shop.
    members: [analyst, support]
    tools: [make_artifact]                     # charts, reports, workbooks, slides
  analyst:
    kind: worker
    description: Knows what the shop sold.
    tools: [sales, query, calculate]
  support:
    kind: worker
    description: Knows what customers wrote in about.
    tools: [tickets, query]

entry: [lead]
memory: {}                                     # remember people across chats
```

`keystone check` lists every problem with its fix before anything runs. [Your first team](documentation/first-team.md)
also says when one agent is the better choice.

## How answers are checked

```text
tool result  →  held under a name  →  the model cites {p1.total}  →  code writes the figure  →  code checks the draft
```

Code sends a draft back when it finds a figure that was typed and not cited, a reference to nothing, a figure given to
the wrong row, or a stated comparison that does not hold. If something is still wrong after the last try, the answer
goes out with the doubt written under it.

## Examples

| Example | Shows |
|---|---|
| [`theatre`](examples/theatre) | One use case [from start to finish](documentation/from-start-to-finish.md): a team, documents, a refund a manager approves, evals |
| [`shop`](examples/shop) | A team over a shop's data, and an MCP server made from an API |
| [`library`](examples/library) | Artifacts, requests, memory, persistent agents, channels, to-do lists, voice |
| [`rota`](examples/rota) | The coding agent fills a volunteer rota |
| [`errands`](examples/errands) | An agent with a computer of its own |
| [`research`](examples/research) | Web search with cited sources |
| [`museum`](examples/museum) | Search in folders of documents |
| [`documents`](examples/documents) | Questions about attached files |
| [`school`](examples/school) | Mail and calendar, with pretended accounts |

```bash
export KEYSTONE_MODEL_BASE_URL=http://localhost:8000/v1 KEYSTONE_MODEL=Qwen/Qwen3-32B
keystone ask -p examples/shop "Which store had the most revenue this week, and what did customers complain about?"
```

The top of each `keystone.yaml` says what to install and what to try.

## Five packages

They are in one repository, are installed separately and share the name `keystone` in your imports.

| Package | What it does | Needs |
|---|---|---|
| [`keystone-core`](packages/core/README.md) | Holds results, so that an answer cites its figures by reference and code writes them | |
| [`keystone-verify`](packages/verify/README.md) | Checks a text against the data it was written from, with or without an agent | core |
| [`keystone-voice`](packages/voice/README.md) | Hears people, reads answers aloud, and holds live calls | core |
| [`keystone-computer`](packages/computer/README.md) | A browser, a terminal and a screen for an agent, which its person can watch and take over | core |
| [`keystone-agents`](packages/agents/README.md) | Agents, teams and everything else on this page | core, verify, computer; voice for calls and the server |

## Install only what you use

With voice or the server, install `-e packages/voice` as well: these packages are not on PyPI yet, so `pip` finds them
only in the checkout.

| For | Install | Also needs |
|---|---|---|
| Artifacts | `pip install -e "packages/agents[artifacts]"` | |
| Coding agent | `pip install -e "packages/agents[sandbox]"` | Docker or Podman, then `keystone sandbox build` |
| Browser and computer use | nothing more | Docker or Podman, then `keystone computer build`; or a server of yours |
| Voice and live calls | `pip install -e "packages/agents[voice,server]"` | a model that hears and one that speaks |
| Web pages, attached files | `pip install -e "packages/agents[web,files]"` | for web search, a search service |
| MCP servers | `pip install -e "packages/agents[mcp]"` | |
| HTTP server | `pip install -e "packages/agents[server]"` | |
| Runs that survive a restart | `pip install -e "packages/agents[storage]"` | Postgres |
| Everything | `pip install -e "packages/agents[all]"` | |

[Getting started](documentation/getting-started.md#install) lists every extra.

## Limits

- **A checked figure can still answer the wrong question.** An agent might take last year's loans when you asked for
  this year's, or revenue when you asked for profit.
- **Not every comparison is caught.** Code checks the comparisons a model states as claims. One it only makes in words
  is asked about once, is recognised in English only, and can go out without a doubt. Answers in plain text
  (`report="text"`, as in the quick start) have no place to state claims.
- **Not tested with Claude, GPT or other closed models.** They can be connected through LangChain, but prompts and
  settings were tuned on open ones. `provider: openai` in the examples means a server with an OpenAI-compatible API,
  not OpenAI itself.
- **Not tried with real accounts yet:** Gmail, Google Calendar, Microsoft 365, Telegram and Langfuse.
- **No web page is in these packages.** The server speaks AG-UI: use
  [keystone-frontend](https://github.com/hsoni0303/keystone-frontend), or a front end of yours.
- **The automated tests cover part of the code:** the arithmetic, the number checks, reading files and tables, making
  files, approvals, teams, chat apps, mail, standing agents, memory, and picking up background work after a crash. They
  call no model, and use no real mailbox, database, container or browser. To check an example's evaluation cases, also without
  a model:

  ```bash
  pip install -e "packages/agents[artifacts]"
  keystone eval check examples/library/library_evals/cases.yaml -p examples/library
  ```

  `keystone eval run` with the same arguments asks your model the questions. [Evals](documentation/evals.md) explains
  the results.

## Contributing

```bash
pip install -e packages/core -e packages/verify -e packages/voice -e packages/computer -e "packages/agents[all]"
pip install --group dev
pytest
```

Ideas, problems and pull requests of any size are welcome. A wrong answer that got past the checks is the most useful
thing you can report: [open an issue](https://github.com/hsoni0303/keystone-agents/issues) with the question, what the
tools returned and the answer. For security problems, see [SECURITY.md](SECURITY.md).

## Licence

[Apache 2.0](LICENSE)
