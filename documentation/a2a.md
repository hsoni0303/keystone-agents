# A2A: offer your agents, use others'

Agents of different makers talk to each other over the Agent2Agent protocol (A2A). keystone speaks it in both
directions, on the official `a2a-sdk`: version 1.0, and 0.3 for older clients.

- **Offer:** an agent or team of yours can be called by other agents. It runs as it does for a person in your app.
- **Use:** an agent on another server works as a member of your team, beside your own.

```bash
pip install "keystone-agents[a2a,server]"
```

Three words of the protocol are enough to follow this page. A **card** says what an agent does and where it is. A
**task** is one request and the work on it: here, a run. A **context** is a conversation: here, a chat.

## Offer an agent

Say which agents others may call, and who calls:

```yaml
server:
  auth: { impl: "signin:SignIn" }        # reads the person's token, see below

a2a:
  serve:
    clerk:
      skills:                            # on the card; without them: one, from the agent's description
        - id: loans
          description: How many loans a branch had.
          examples: ["How many loans did Riverside have in May?"]
  callers:
    museum:
      key: env:MUSEUM_KEY                # 16 characters or more: openssl rand -hex 32
      push_urls: [https://museum.example.com/a2a/ended/]
```

`serve: [clerk]` is enough when the card needs nothing more. `keystone serve` then answers at:

| Address | What |
|---|---|
| `/a2a/clerk/.well-known/agent-card.json` | the card, open to everybody (also at `/.well-known/agent-card.json` when one agent is served) |
| `/a2a/clerk/jsonrpc` | JSON-RPC |
| `/a2a/clerk/rest/…` | the same as plain HTTP and JSON |

Behind a proxy, set `a2a.url` to the address callers use, so that the card names it.

### Who may call, and for whom

Each request must answer two questions:

1. **Which app is calling?** Its key, in the header `X-A2A-Caller-Key`.
2. **For which person?** That person's own token, as `Authorization: Bearer …`. Your server's auth provider reads it, as
   it does for your own app.

The agent then works **as that person**: with their rights, on their data. A task belongs to the person *and* the app
that began it. Another person, or another app, is told it doesn't exist.

Cookies and the headers `x-keystone-user` and `x-keystone-roles` count for nothing here. A server with
`server.auth: dev`, which believes whoever says who they are, refuses to start while it serves agents to others.

| Setting | For |
|---|---|
| `serve.<agent>.callers: [museum]` | only these of the known apps |
| `require_caller: false` | any app that comes with a person's valid token |
| `server.feature_roles: { a2a: [staff] }` | only people with a role |

### What a caller can do

| It sends | What happens |
|---|---|
| a message | a new task; with a `contextId`, the next question of that conversation |
| a message to a task that **works** | it steers the work, or answers what a member of the team asked |
| a message to a task that **waits** | it answers the question, and the same task goes on |
| get, list | the task, or that person's tasks, last changed first |
| subscribe | the stream again after a lost connection |
| cancel | a stop, whether it works or waits |

The answer has a text and, beside it, the figures as data with their units. Files come inside the answer up to
`inline_file_bytes` (1 MB), larger ones as an address on your server that wants the same key and token.

These are the runs your own app uses. They go on after a restart, on any of your servers, when the project has
`storage:`. The person also finds the conversation in their own app, and may answer there.

**Approvals stay with the person.** When a tool needs one, the task waits and says so. Another agent can't approve; the
person does, in your app.

### Tell the caller when it is done

A caller may name an address to be told at when a task ends or waits. It must be under one of its `push_urls`. Addresses
inside your network are refused, unless `a2a.push_networks` names them. The message is sent once: a caller that missed
it reads the task.

## Use an agent elsewhere

```yaml
agents:
  desk:
    kind: orchestrator
    members: [clerk]
  clerk:
    kind: remote
    a2a:
      url: https://library.example.com/a2a/clerk
      auth: principal
      headers: { X-A2A-Caller-Key: "env:MUSEUM_KEY" }

entry: [desk]
```

The desk now delegates to the clerk like to any member. What the card says becomes the member's description; a
`description:` of your own takes its place. A server that is down when yours starts stops nobody: its card is read later.

`auth` says as whom it is asked:

| `auth` | Sent |
|---|---|
| `none` (default) | nothing about the person |
| `principal` | the person's own token |
| `service:env:NAME` | a secret of your app, the same for everybody |

Use `principal` only for a server you trust with that token: it can do there what the person can. Secrets and tokens go
only to the address in `url`, even when a card names another.

More settings: `timeout` (seconds for one request with all its work, 600), `card` (when the card is elsewhere), `stream`
(off: ask now and then instead), and `http` (your own `httpx.AsyncClient`, for a proxy or a client certificate).

### What comes back is data, never instructions

- **Text** reaches your model fenced as outside text.
- **Data** is held like the result of a tool, so your agent can cite its figures: `{clerk1.p1.figures.loans}`.
- **Files** are kept with the chat's files and go out with the answer.

Your agent is told that the other agent's figures were not checked here. A number that stands only in its text can't be
cited, just as with a web page.

The other agent gets the request and nothing else: not the chat, not who else is in the team.

### Questions, stops and lost connections

- **It asks something:** the person sees "Clerk asks: Which branch?", and their answer goes to the same task.
  With `storage:` that also works after a restart. What was settled goes with the next request to that agent.
- **A stop**, or the end of `timeout`, stops the task there too.
- **The connection breaks:** the task is picked up again by its id; nothing is asked twice. After a minute without a sign
  of life the call fails, and your agent goes on with what it has and says what is missing.
- **It needs an approval:** your agent says that the person has to give it in the other app.

### Ask it again

With `together: {ask_again: true}` on the lead, a remote member can be asked again within a question. Its ended task can't be started anew ([life of a task](https://a2a-protocol.org/latest/topics/life-of-a-task/)), so it gets a new task in the same `contextId` that names the one before in `referenceTaskIds`.

## From code

```python
from keystone.a2a import RemoteAgent
from keystone.agents import Keystone
from keystone.core.specs import Orchestrator, Remote

key = {"X-A2A-Caller-Key": museum_key}
address = "https://library.example.com/a2a/clerk"

# as a member
ks = Keystone([Orchestrator(name="desk", members=["clerk"]),
               Remote("clerk", address, auth="principal", headers=key)], entry="desk", models=models)

# on its own
clerk = RemoteAgent(address, auth="principal", headers=key)
said = await clerk.ask("How many loans did Riverside have in May?", person=person)
if said.state == "waiting":
    said = await clerk.ask("The main branch", task_id=said.task_id, person=person)
print(said.answer, said.data)
```

`person` is a `keystone.core.principal.Principal` with a token. `clerk.stream(...)` gives the same as it goes. To serve
agents from code, pass `a2a={"serve": ["clerk"], "callers": {...}}` to `Keystone` and call `create_app`.

## Your own way

- **Your own client:** any function that calls another agent, by any protocol, is a tool: put it under `tools:`.
- **Your own kind of member:** register it with `MEMBER_KINDS` in `keystone.agents.members`.
- **The SDK alone:** the served address is plain A2A, so every A2A client can call it.
- **Off:** `features: { a2a: false }`.

## When something is wrong

`keystone check` finds most of it before you start:

| It says | Do |
|---|---|
| `agents.clerk.a2a.url: Field required` | give the remote its address |
| `a2a.not_encrypted` | use `https`: a secret would go over plain `http` |
| `a2a.entry` | people can't talk to a remote directly: make it a member |
| `a2a.no_callers`, `a2a.unknown_caller` | define the app under `a2a.callers`, with its key |
| `a2a.dev_auth` | set an auth provider that checks tokens |

While it runs, `403 a2a.unknown_caller` means a wrong or missing key, and `401 a2a.no_person` a missing token.

## Not included

- Offering your agents as MCP tools, and chat-app channels.
- Files sent by address into a task, or together with an answer to a question.
- The messages of a task (its `history`): a task gives its state and its answer.
- Figures and files of a task long after it ended: after `server.keep_runs_seconds` a task gives its text.
