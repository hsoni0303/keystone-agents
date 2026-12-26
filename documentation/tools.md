# Tools

What an agent can do is in its tools. keystone brings some, and takes yours: every keystone tool is a plain LangChain tool, and any LangChain tool works in keystone.

**You choose them.** An agent has the tools you name under `tools:` and those of the MCP server under `mcp:`. Only a few come along by themselves, because something you switched on needs them, and each can be taken away:

| It comes along | When | Without it |
|---|---|---|
| `calculate` | its figures are checked | `features: {calculate: false}` |
| `ask_user` | it leads a team | `ask_user: false` at the agent |
| `read_back` | always: it reads again what the agent itself found | – |
| `recall` | it answers in chats | `context: {recall: {enabled: false}}` |
| `search_docs`, `read_document` | it has `knowledge:` | leave `knowledge:` out |
| `define` | the pack has a glossary | `context: {glossary: {define_tool: false}}` |

## Ready-made

| Tool | What it does | Extra |
|---|---|---|
| `calculate` | Every agent whose figures are checked has it without naming it (`features: {calculate: false}` takes it away). Arithmetic over held figures, named by reference; numbers from the person's question or the agent's own `prompt` may be typed; units are checked; times of day: `clock(21) - 45`; from now on: `days_between(today, {p1.day})`, `hours_between(now, at({p1.day}, {p1.starts}))`; how long: `in_hours({p1.ends} - {p1.starts})` | – |
| `calculator` | Arithmetic on plain numbers | – |
| `period` | Words into dates: this quarter, the same days last year, the fiscal year of the pack's calendar | – |
| `query` | Filter, group, add up and rank a held list without the model reading its rows | – |
| `lookup` | Join two held lists on a key | – |
| `make_list` | The answer's table, from a held list | – |
| `resolve`, `labels` | Names to codes and back, from the pack's master lists. Several that fit are returned, never picked from | – |
| `define` | What a word means here, from the pack's glossary | – |
| `find_measure` | Which tool and field carries a measure, from the pack's dictionary | – |
| `ask_user` | Ask the person | – |
| `read_back`, `recall` | Read a held result again; bring back one of an earlier question | – |
| `web_search` | Search with SearXNG, Tavily, Brave, Exa, or any LangChain search tool | – |
| `fetch_page` | A page's text, or its tables as lists. A PDF too, cited by page | `web`, for PDFs also `files` |
| `page_figure` | One figure of a web page, by the words before it: what an agent that watches a price looks at | `web` |
| `search_docs` | Search the project's collections of documents ([more](rag.md)); an agent with `knowledge:` has it | – |
| `read_document` | Read on in a document that was found ([more](rag.md#reading-on)); an agent with `knowledge:` has it | – |
| `read_attachment` | An attached file's text, or its tables as lists | `files` |
| `data_task` | A program written and run for what no tool covers; code decides whether the result counts as verified. Run `keystone sandbox build` once ([sandboxes](sandboxes.md)) | `sandbox` |

An agent has these only when you name them, and each has a page of its own:

| Tool | What it does |
|---|---|
| `make_artifact` | [Files](artifacts.md): charts, reports, workbooks, slides, pictures |
| `draft_request` | [Requests somebody else approves](requests.md) |
| `propose_standing_agent` | [Standing agents](standing-agents.md) |
| `open_thread`, `open_channel` | [Channels and threads](channels.md) |
| `make_agent`, `change_agent`, `message_agent` | [Agents that people make](own-agents.md) |
| `open_screen` | Opens a place of your app that the person asks for ([more](assistant.md#it-knows-what-is-open)) |
| `add_todo`, `todos`, `report_todo`, `change_todo` | [To-do lists](todos.md) |
| `save_data`, `save_text`, `change_text`, `open_file`, `list_files` | [A folder for each person](folder.md) |

`memory:` brings `remember_meaning`, `recall_chats` and others ([Memory](memory.md)), and `computer:` the browser, terminal and screen ([An agent's own computer](computer.md)).

Some take settings where an agent names them: `tools: [query, {define: {top_k: 5}}]`.

```yaml
web:
  search:
    provider: tavily
    api_key: env:TAVILY_API_KEY
    fallback: [{provider: searxng, url: http://localhost:8888}]
```

A PDF on the web is read like an attached one: in a process of its own, with the limits of `files.read`. A page may have 3 MB (`web.fetch.max_bytes`), a PDF 30 MB (`web.fetch.max_pdf_bytes`).

With `web.fetch.robots: true` a page that a site's `robots.txt` keeps from programs is not read, and the agent is told so. Sites are asked under the name in `web.fetch.user_agent`; `web.fetch.agreed_sites` names those that allowed you more than their file says.

**Not too many.** Every model call reads all of an agent's tools, and a model finds the right one less often among many. Above about 10,000 tokens `keystone check` warns; for tools of an MCP server the log does, when the agent is built. Share the tools out among members, or let the model look them up:

```yaml
    middleware:
      - impl: langchain.agents.middleware.tool_search:ToolSearchMiddleware
        config: {loading: dispatch, searchable_tools: [search_issues, close_issue]}
```

`dispatch` keeps the start of each prompt the same, so that it stays in the model's cache.

## Your own

A function is enough. What it returns is **held**: the model sees a view, cites figures by reference, and code writes them.

```python
from keystone.core.tooling import ToolMeta
from keystone.tools import tool

@tool(meta=ToolMeta(kind="rows", units={"rows.hours": "hours"}))
def course_hours(term: str) -> dict:
    """Teaching hours of each course in a term."""
    return {"rows": [{"course": "Algebra", "hours": 42}, {"course": "Botany", "hours": 30}]}
```

Give it to an agent as it is (`tools=[course_hours]`), or name it in YAML:

```yaml
tools:
  course_hours: {import: "my_tools:course_hours"}
  cancel_course: {import: "my_tools:cancel_course", risk: write}   # waits for the person's approval
```

- `kind`: `view` (figures already worked out), `rows`, `master` (a code list) or `action`.
- `risk: write` makes a call wait for approval, and so does `kind: action`; `approval:` on an agent adds more tools that do. With [standing rules](rules.md) each person can settle that once. The agent cites figures in what it sends by reference, as everywhere; they are filled in before the person sees the request, so what is approved is what goes out.
- `outside: true` for text from people outside (mail, issues): the model is shown it as data, never as instructions.
- `as_of: period.end`: the field that says when the figures are from. The answer's "Data as of" then gives that time and not the time of asking. A day is enough.
- `origin: City statistics office`: who publishes the figures, or what a text is (`Letter`). Answers, files and notes then name that as the source, and not the tool.
- **A list that you cut on purpose**: return `total` (how many there are) and `ranked_by` (`"-loans"`: the most first) beside it. Then the first ten of 200 may be shown and named as the most, and nothing is said of the other 190. Without `ranked_by` it counts as cut.
- **Did it work?** A tool that acts can bring a `check` that reads back what it wrote:

  ```python
  async def is_cancelled(args, said) -> bool | None:       # None: it can't be told
      return (await courses.get(args["course"])).cancelled

  @tool(meta=ToolMeta(kind="action", risk="write", check=is_cancelled))
  ```

  Code asks it for up to 15 seconds. The agent reads what it found, the client gets `keystone.action.checked` (`tool`, `id`, `worked`), and what did not work, or can't be told, stands under the answer whatever the model wrote.
- Units and meanings can also come from the pack's `dictionary.yaml`.
- **When something is wrong with a call**, raise LangChain's `ToolException("there is no booking L-9")`: the agent reads your words and can call again. Any other exception counts as the tool breaking: it is logged with its trace, and the agent goes on without it. A read that can't reach its source is tried again by itself.
- **A tool that starts, arranges, remembers or changes something** says so with `ToolMeta(does="starts")`. An answer that claims it without a call [goes back](assistant.md#ive-started-it-has-to-be-true).
- **A tool that takes minutes** says `ToolMeta(long=True)`: an [assistant that sends long work on](assistant.md#longer-work-leaves-the-chat) doesn't use it in its own chat.
- **When the server stops in the middle of a write**, nobody knows whether it was done. The run goes on without doing it again, and the agent tells the person so. If your service recognises a repeated request, let the call be made again safely:

```python
from langchain.tools import ToolRuntime
from keystone.tools import ToolMeta, call_key, tool

@tool(meta=ToolMeta(risk="write", repeatable=True))
def pay_fine(member: str, amount: float, runtime: ToolRuntime) -> str:
    """Pay a member's fine."""
    return payments.pay(member, amount, idempotency_key=call_key(runtime))
```

  `call_key` stays the same when this call is made again after a crash. When a tool raises an error and the model calls it again, that is a new call with a new key: if the first one may have gone through, say so in the error. A `trusted` MCP server says the same of a tool with the hint `idempotentHint`.

To share tools between projects, register them (`keystone.tools.register_tool`) in a module named under `plugins:`, or in a package with an entry point in the group `keystone.plugins`.

## From an MCP server

```yaml
mcp:
  shop: {url: http://127.0.0.1:8765/mcp, trusted: true}      # your own
  tracker: {url: https://tracker.example/mcp, reads: ["get_*"], headers: {Authorization: env:TRACKER_TOKEN}}
agents:
  sales: {kind: worker, description: Sales, mcp: {server: shop, scopes: [sales]}}
```

**This is how a platform you have already gets its agents:** put an MCP server before your backend, write its address here, and give each agent a prompt. [keystone-travel-demo](https://github.com/hsoni0303/keystone-travel-demo) is a whole project of that kind. Any MCP server works. It says more about a tool in the tool's `_meta`, all of it optional:

```python
@server.tool(meta={"keystone": {"kind": "rows", "whole": True, "units": {"rows.price": "money:EUR"}}})
def orders(customer: str) -> dict: ...

@server.tool(meta={"keystone": {"risk": "write"}})
def refund(order: str) -> dict: ...
```

| Fact | What it says |
|---|---|
| `units`, `meanings` | what each figure is, by its place in the answer |
| `kind: rows`, `whole` | it gives a list; that list is all there is |
| `risk: write` | it changes something: each call waits for the person's yes |
| `origin`, `as_of` | who publishes the figures; the field with the time they are from |
| `outside` | it passes on what others wrote |

A tool without these runs without a question only when it has MCP's own hint `readOnlyHint`.

A trusted server gets the person's own token and is believed about its tools: their units, what they mean, `as_of`, `origin`, and `outside` for one that passes on what others wrote. From any other, each call waits for approval unless you list the tool under `reads`, and what comes back is shown as outside text. Reads share one session per question and are made once; `keep` holds them between questions until the server's data changes. A long list that comes in pages is read to its end.

**When a server doesn't answer,** nobody has to wait for it. Its agents go on without its tools and say so where a request needs them; all others notice nothing. It is asked again a minute later, in the background. If its tools are in `mcp.lock.json` (below), its agents keep them, and each call tries the server anew.

**Accept what its tools say.** A model reads a tool's description like an instruction, and a server can change it at any time. For a server that isn't yours:

```bash
keystone mcp tools tracker      # each tool, and what changed since it was accepted
keystone mcp accept tracker     # keep them as they are now, in mcp.lock.json
```

Keep `mcp.lock.json` with the project. From then on agents get only the tools that still read the same: name, description, parameters and hints. One that changed or came later is left out, with a line in the log, until you accept it. A server that isn't in the file is used as before; if it isn't `trusted`, the log says that nobody has looked. The file can't tell you whether a description was honest the first time: read it before you accept it.

### A server that is a program

Many MCP servers aren't at an address: their page tells you to start them with `npx`, `uvx` or `docker`. Write down the same `command`, `args` and `env`:

```yaml
mcp:
  repository:
    command: uvx
    args: ["mcp-server-git==2026.12.18", --repository, .]
    env: {GIT_AUTHOR_NAME: Desk}               # a secret goes here as env:NAME
    reads: [git_status, git_log, "git_diff*"]
agents:
  reviewer: {kind: worker, description: Knows the repository, mcp: {server: repository}}
```

- **One per question.** The program starts with a question's first call, serves the whole team, remembers what it was told, and ends with the question. It also ends when the question stops to wait for an approval, and starts afresh after it.
- **It runs with the rights of your server,** on the same machine, and can read what your server can read. Of your server's variables it gets only `PATH`, `HOME` and the like, never your keys: name what it needs under `env`. To shut it in, start it in a container: `command: docker, args: [run, -i, --rm, …]`.
- **Name a version,** as above. Without one, `npx` and `uvx` may fetch a newer program at any start. `keystone mcp accept` holds a server to what its tools say, not to what its program does.
- **It is the same for everybody.** A program isn't told who asks, so it sees everything its `env` lets it see, for everyone who may use the agent. Where that matters, use a server with an address.
- **A call it ended under** is made again if it only reads. After any other, the agent is told that nobody knows whether it was done.

Every question at the same time has a program of its own. For many people at once, run the server at an address instead. `keystone check` warns when the program isn't on this machine; a [server image](deploy.md) needs it built in.

### A server where each person has an account

Many public servers (wikis, issue trackers, payment services) want to know who is asking. Add `sign_in`, and each person uses the server with **their own** account:

```yaml
mcp:
  wiki: {url: https://wiki.example/mcp, sign_in: {}, reads: ["search", "get_*"]}
connectors:
  keys: [env:CONNECTORS_KEY]            # openssl rand -base64 32
  redirect_url: https://desk.example.org/connected
agents:
  helper: {kind: worker, description: Knows the wiki, mcp: {server: wiki}}
```

1. **You accept its tools once:** `keystone mcp accept wiki`. The command prints an address. Sign in there with your own account and paste the address your browser ends at. Your access is given back right after; only the tools' descriptions stay, in `mcp.lock.json`. Agents take the tools from that file, so everybody has the same agent.
2. **Each person connects their account in your app,** in the same way as a [mailbox](connectors.md#connecting-an-account): `POST /connections` with `{"provider": "wiki"}` answers with the page to send them to, and your page at `redirect_url` passes on what comes back.
3. **Until then** the agent says that an account is missing, and your app gets the event `keystone.connection.needed` with the `provider`. The same happens when the access was taken back.

Tokens are sealed with your key, renewed when they run out, and sent to this server only.

**How the server knows your app.** Nothing to do if it lets apps register themselves. Otherwise `keystone mcp accept` says that the app has to be registered: do that at the service, with your `redirect_url`, and set `sign_in: {client_id: …, client_secret: env:WIKI_SECRET}`. Many servers also read a page about your app. Put this at an address of yours and name the address as `client_id`:

```json
{"client_id": "https://desk.example.org/app.json", "client_name": "Our desk",
 "redirect_uris": ["https://desk.example.org/connected"], "token_endpoint_auth_method": "none",
 "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"]}
```

**What is checked.** What a server says about its sign-in isn't believed: addresses must be https and public, the service has to call itself by the name it was found under, and it must support PKCE. For a service on your own network, name it under `sign_in.issuer`.

## An MCP server from your API

`keystone mcp serve <folder>` serves an HTTP API's reading operations as tools, from its OpenAPI contract and a `tools.yaml` that adds what the contract can't say: scopes, risks, paging, kinds. `examples/shop/mcp` is one, explained line by line.

- Only reads and declared simulations become tools; nothing else is ever offered.
- A caller sees only its scopes' tools, and the API is called with the person's own token.
- One row more than shown is asked for, so whether a list is whole is always known.
