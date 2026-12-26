# Server and UI

`keystone serve` puts your agents behind HTTP, so that many people can use them at once: each with their own chats, files and memory. It speaks [AG-UI](https://docs.ag-ui.com), an open protocol between agents and front ends. The page for it is [keystone-frontend](https://github.com/hsoni0303/keystone-frontend), a repository of its own: take all of it or only the parts you want. Any other client that speaks AG-UI works too (CopilotKit, assistant-ui, or your own page).

## Try it

```bash
pip install -e "packages/agents[server]"
keystone serve -p examples/library     # http://127.0.0.1:8000, every route described at /docs
```

Ask a question. The reply is a stream of events; the answer comes as `keystone.answer`:

```bash
curl -N http://127.0.0.1:8000/agents/librarian \
  -H "Content-Type: application/json" -H "x-keystone-user: ana" \
  -d '{"threadId": "t1", "runId": "r1", "state": {}, "tools": [], "context": [], "forwardedProps": {},
       "messages": [{"id": "m1", "role": "user", "content": "How many loans did Harbour have this year?"}]}'
```

`threadId` is the chat and `runId` this question. You choose both; use a new `runId` for each question. Then open the chat again with `GET /threads/t1/messages`.

Inside a program of your own:

```python
from keystone.agents import Keystone
from keystone.server import create_app

app = create_app(Keystone.from_yaml("examples/library"))      # a FastAPI app
```

Without a database, everything is kept in memory: one process, and a restart loses it. With `storage:` it stays, and several servers can share it: [Keeping chats and runs](storage.md).

### Changing an earlier question

Send the question again with the `id` it had and the new text. The chat goes on from before it: the old question and everything after it are no longer part of the chat. What tools did in the meantime is not undone.

With a database, the last 20 questions can be changed (`storage.keep_states`). For an older one the run ends with `RUN_ERROR` and the code `chat.too_long_ago`, and the chat stays as it was.

### What a question can say besides

In `forwardedProps`:

| Field | |
|---|---|
| `depth` | [how deep](bounds-and-aim.md#how-deep-to-look) to look: a step of the project's `depth:`. Another is a `422 depth.unknown` |
| `hand_on_to` | the agent that is to [answer in this chat](assistant.md#handing-a-question-on-in-the-same-chat) in place of the one asked. One it doesn't hand on to is a `422 agent.not_handed_to` |

## When a run waits for the person

A run stops when an agent asks something, or wants to use a tool that needs a yes. The client gets the event `on_interrupt`. `GET /threads/{id}/messages` lists the same under `waiting`, each with its `id`, so it can be answered days later.

A client made for AG-UI 1.0 looks for the pause in the last event of the run (`outcome: interrupt`). Switch that on with `server: {interrupt_outcome: true}`; `on_interrupt` still comes too. It is off because clients that answer through `forwardedProps.command.resume` stop answering once they see it.

To answer, call `POST /agents/{name}` again with the same `threadId`, a new `runId`, no messages, and:

```json
{"resume": [{"interruptId": "…", "status": "resolved", "payload": "Harbour"}]}
```

- A **question** takes the answer as text.
- An **approval** takes `{"decisions": [{"type": "approve"}]}`, with one decision for each entry of `action_requests`: `approve`, `edit`, `reject` or `respond`.

A second answer to the same question is refused with `409 question.answered`.

## Routes

### Asking, and following a run

| Route | What it does |
|---|---|
| `POST /agents/{name}` | Ask, or answer a run that waits. The reply is a stream of events |
| `GET /threads/{id}/runs/{run}/stream` | Attach to a run again: what was missed (`Last-Event-ID` or `?after=`), then live |
| `POST /threads/{id}/runs/{run}/cancel` | Stop it |
| `GET /threads/{id}/workflows`, `POST /threads/{id}/calls/{call_id}/stop` | What its agents did [piece by piece](workflows.md#what-a-client-sees); stop one of them, the others go on |
| `POST /threads/{id}/steer` | A message to the agents at work: `{"text": "only this year"}` |
| `POST /threads/{id}/answer-now` | Stop working and answer with what is there. A model that is still only thinking is asked again at once; a reply that has begun is kept |
| `/threads/{id}/queue` | Questions that wait for the running one: list, add, edit, move, remove, pause; `…/{item}/run` starts one now, `…/{item}/steer` sends it to the running one |
| `/threads/{id}/unread/{message}` | A message that came too late to be read: `POST …/ask` asks it, `DELETE` drops it |

A run goes on when the connection closes.

### Chats and what belongs to them

| Route | What it does |
|---|---|
| `GET /threads` | The person's chats, the last used first. Each says what its last run does: `working`, `waiting`, `finished`, `failed` or `cancelled`. `?archived=true` for those put away, `?all=true` for the chats of standing agents too |
| `GET /assistant` | the person's [one lasting chat](assistant.md#the-lasting-chat) with the agent of `role: assistant`: `agent`, `label`, `thread_id`, and all of `GET /threads/{id}/messages`, with its news between the messages (`news`) |
| `GET`, `PATCH`, `DELETE /threads/{id}` | One chat; change `title`, `pinned` or `archived`; delete it with everything kept for it. A question brings an archived chat back |
| `GET /threads/{id}/messages` | What was said, each with its time (`at`), what waits (`waiting`), the run to attach to (`running`), which `agent` answered last, and `sent_meanwhile`: what the person sent while a question was worked on (`question`: its id, `id`, `text`) |
| `/improvements` | what was found to make agents better, for the roles that may change them: [improve](improve.md) |
| `/binders`, `/notes`, `/skills`, `/preferences`, `/notices`, `/shares`, `/shared` | what a person keeps, sets, is told and shares: [binders](binders.md), [notes](notes.md), [skills](skills.md), [preferences](preferences.md), [notices](notices.md), [shares](shares.md) |
| `/brief` | the person's [brief each morning](brief.md): whether, when, which sections |
| `GET /spending`, `GET /threads/{id}/spending` | what the person's days and one chat used, and what is left of a limit: [limits](bounds-and-aim.md) |
| `/threads?search=` | [find a chat](search.md) by what was said |
| `/threads/{id}/attachments` | Files the person attached: add, list, read, remove |
| `…?preview=true` on a file of a chat or of the folder | [what is in it](#previews), to show it without its program |
| `/threads/{id}/artifacts` | [Files agents made](artifacts.md): list, remove; `…/{artifact}/files/{name}` gives one |
| `POST /threads/{id}/artifacts/{artifact}/page`, `GET /pages/{address}`, `POST /threads/{id}/artifacts/{artifact}/data` | [Small web apps](apps.md): an address for a short time, the page, its data as of now |

### Everything around the chats

| Route | What it does | Guide |
|---|---|---|
| `GET /waiting` | Everything that waits for the person, in one list | [To-do lists](todos.md#what-waits-for-a-person) |
| `GET /activity` | What was done while the person was away, what goes on, what comes next | [Standing agents](standing-agents.md#while-you-were-away) |
| `GET /did` | All that was done for the person and why, a page at a time | [Standing agents](standing-agents.md#while-you-were-away) |
| `/own-agents`, `/threads/{id}/own-agent`, `/team` | Agents the person made, whose a chat is, and whom of the team they do without | [Agents that people make](own-agents.md) |
| `POST /pause`, `POST /resume` | Hold everything that works for the person without them, and let it go on | [Standing agents](standing-agents.md#pause-everything) |
| `/standing` | Agents that run by themselves, and what they told (`/standing/news`) | [Standing agents](standing-agents.md) |
| `POST /hooks/{id}` | Another system wakes a standing agent, with a signed call | [Standing agents](standing-agents.md#woken-by-another-system) |
| `/channels`, `PUT /threads/{id}/channel`, `GET /threads/{id}/opened`, `GET /work` | Topics that chats stand under, and chats that agents opened | [Channels and threads](channels.md) |
| `/todos` | The list a person shares with their agents | [To-do lists](todos.md) |
| `/folder` | The files a person shares with their agents: list, read, upload, delete | [A folder for each person](folder.md) |
| `/connectors`, `/connections`, `/outbox` | The person's mailboxes and calendars, and the drafts that wait for them to be sent | [Mail and calendar](connectors.md) |
| `/speech`, `/speech/transcribe`, `/threads/{id}/messages/{message}/speech` | A recording as text, an answer read aloud | [Voice](voice.md) |
| `POST /calls`, WebSocket `/calls/line` | A live call in one of the person's chats | [Live calls](live-calls.md) |
| `/chat-apps` | The person's accounts in chat apps: a code to link one, and the end of a link | [Chat apps](chat-apps.md) |
| `/threads/{id}/answers/{answer}/feedback`, `…/problem` | What the person thinks of an answer | [Observability](observability.md#feedback) |
| `GET /review`, `GET /review/{code}` | Answers found wrong, for the roles you name | [Observability](observability.md#feedback) |
| `/rules` | What agents may do without asking, must ask about, or never do | [Standing rules](rules.md) |
| `/requests` | Requests that somebody else approves | [Requests](requests.md) |
| `/memory` | What is remembered of the person | [Memory](memory.md) |
| `/computer` | The computer their agents use: watch it, take it over | [An agent's own computer](computer.md) |
| `/agents/specs` | Agents changed while the app runs | [Changing agents](editing-agents.md) |
| `/a2a/{agent}` | Agents served to other systems | [A2A](a2a.md) |

### About the server

| Route | What it does |
|---|---|
| `GET /agents` | Whom one can talk to. `role` is `assistant` for the one agent each person has, `can_call` says whether it takes calls |
| `GET /capabilities` | Each feature: on or off for this person, and why it is off. A client can hide what is off. `files` and `artifacts` say in `keep_days` how long they are kept, `null`: until they are deleted. `standing`, `own_agents` and `approvals` name in `parts` what of theirs the project switched on: `try`, `fewer`, `webhook`, `updates`; `team`; `from_chat`. A project adds features of its own in Python: `ks.own_features["map"] = lambda person: None` (or the reason why it is off for them) |
| `GET /health`, `GET /ready` | Is it up; is it taking questions (503 while it stops, or while its database or a model server doesn't answer) |

**Lists** that can grow come in pages: `?limit=` (50, at most 200) and `?after=` the `next` of the page before.

**A refusal** is always `{"detail": {"code": "…", "reason": "…", "fix": …}}`. Decide by the `code`; the reason is for people, and `fix` says how to go on (`null` where nothing is known). What isn't the person's own is answered with 404, as if it weren't there. A request of the wrong form gets 422 `request.malformed`, with `problems`: each with `where` (`body.title`) and `reason`.

## Events

Beside AG-UI's own events, keystone sends `CUSTOM` events named `keystone.<type>`. A client can ignore all of them but `keystone.answer`, and use the others to show what is going on.

What an event holds is in `value.data`. `value` also names the `type`, the `agent`, the `call_id`, keystone's own `run_id` and the time (`at`); what isn't known is `null`.

| Event | Sent when | Data |
|---|---|---|
| `answer` | the checked answer is there | `text`, `doubts` (what is not certain, in words for the reader; `text` ends with them), `flags` (the same for a developer), `data`, `data_as_of`, `figures` (each with its `value`, `unit`, how it `reads` and its `meaning`, where the tool gave one) |
| `answer.left_out` | statements the checks still refused were taken out ([`refused: leave_out`](first-team.md)) | `count` |
| `chat.titled` | the chat got its name | `thread_id`, `title` |
| `run.carried_on` | another server goes on with the run | `run_id` |
| `steer.unread` | the run ended before anyone read a message | `id`, `text`, `why` |
| `standing.told` | a standing agent has news (only in `GET /standing/news/stream`) | the news |
| `question.asked` | an agent asks the person | `question`, `options`, `assumption`, `agent` |
| `agent.started`, `agent.finished` | an agent began or ended | `agent`, `kind`; at the end also `flags` |
| `agent.replaced` | a run goes on with today's version of an agent | `agents` |
| `delegation.started`, `delegation.finished` | a lead gave work to a member, and got it back | `member`, `call_id`; `need`, then `status`; `round` when the member was asked again (2, 3 …) |
| `route.chosen` | a question went straight to one member | `member` |
| `handoff` | a member passed the question to another | `to`, `reason` |
| `plan.updated` | the plan was made or changed | `version`, `plan`, `kept` |
| `note.sent` | a member [told or asked](working-together.md) another something | `to`, `asks`, `text` |
| `board.changed` | a piece of the team's work moved, where the team has a [board](working-together.md) | `pieces`: each with `id`, `member`, `need`, `status`, `call`, `waits_for`; a suggested one also `by`, `why` |
| `remote.status` | an agent elsewhere says how far it is | `state`, `text` |
| `results.held` | a tool's result was kept | `result_id`, `kind`, `source` |
| `tool.called` | a tool begins to run: not while it waits for a yes | `tool`, `id` of the call |
| `tool.failed` | a tool failed | `tool`, `error` |
| `workflow.started`, `workflow.phase_started`, `workflow.piece_started`, `workflow.piece_ended`, `workflow.phase_ended`, `workflow.ended` | a lead [works through a list](workflows.md) with its members | the phases; each with how many pieces, and how many were done, failed or not run |
| `tool.left_at_work`, `tool.came_back` | a [slow tool](slow-tools.md) goes on while its agent does other work; what it brought is there | `name`, `tool`; the second also `seconds` |
| `task.step_started`, `task.step` | a step of a data task began or ended | `step`; `doing`, then `ok` |
| `answer.part` | in a live call: a checked sentence of an answer that is still being written | `text` |
| `answer.refused`, `report.refused` | the checks sent a draft back | `problems`, `attempt` |
| `answer.accepted`, `report.accepted` | a draft passed, or went out with flags | `flags`, `attempts` |
| `answer.sent_back` | sent beside `answer.refused` when the agent ends in plain text; show one of the two | `target`, `problems` (how many), `attempt` |
| `answer.addresses_removed` | web addresses that nobody gave were taken out | `count` |
| `steer.received`, `steer.delivered` | a message came in; an agent read it | `id`, `text`, `target`; `ids`, `count` |
| `answer_now.asked` | the person wants the answer now | nothing |
| `artifact.started`, `artifact.made` | a file is being made; it is there | `kind`, `title`; `artifact` |
| `request.drafted` | a [request](requests.md) was drafted | `request` |
| `draft.made` | a [mail or an event](connectors.md) was drafted and waits for the person to send it | `draft` |
| `connection.needed` | a tool wants an [account](connectors.md) that the person hasn't connected, or has to connect again. Show them the way there | `provider`, `why` |
| `standing.repeated` | code gave a standing agent's [answer again](standing-agents.md#the-same-answer-with-new-figures) | `standing` (`id`, `name`, `reads`: how many calls) |
| `standing.proposed` | a [standing agent](standing-agents.md) waits to be confirmed | `standing` |
| `thread.opened`, `channel.opened` | an agent opened a [chat or a channel](channels.md) | `thread_id`, `title`, `channel`, `agent`, `depth`, `takes` (the seconds such work mostly takes, `null` until five were done); `channel` |
| `work.sent_on` | a tool of the assistant was not run: longer work goes to [a chat of its own](assistant.md#longer-work-leaves-the-chat) | `tool` |
| `work.handed_on` | another agent answers [in this chat instead](assistant.md#handing-a-question-on-in-the-same-chat): attach to that run | `agent`, `run_id` |
| `skill.opened`, `skill.kept` | an agent follows one of the person's [skills](skills.md), or wrote one down that they agreed to | `id`, `name` |
| `todo.added`, `todo.changed`, `todo.reported` | an agent wrote on the [to-do list](todos.md) | `id`, `title`; the first two also `state` |
| `action.allowed` | a tool ran without asking, by a [standing rule](rules.md) | `tool`, `rule` |
| `action.checked` | code looked whether an [action worked](tools.md#your-own) | `tool`, `id`, `worked` (`null`: can't be told) |
| `rule.offered` | the person said a [stricter rule](rules.md#said-in-the-chat); it holds in this chat | `id`, `tool`, `may`, `said` |
| `agent.made`, `agent.changed`, `agent.deleted` | the person said yes to [an agent of their own](own-agents.md), or to a change | `id`, `name` |
| `memory.saved` | something was [remembered](memory.md) | `kind`, `key`, `text`, `before`, `source` |
| `computer.not_opened` | an address was refused, or did not open: nothing new is on the screen | `site`, `why` |
| `folder.saved` | an agent wrote a file into the person's [folder](folder.md) | `path`, `by`, `how` (`data`, `text`, `program`) |
| `research.wants_person` | a page opened in the browser, in a [research](research.md) or for `fetch_page`, lets only a person in: take the computer and give it back, or say no by giving it back without taking it. It stands in `GET /waiting` meanwhile | `url`, `site`, `wants`, `seconds` |
| `research.person_over` | that is over | `site`, `through` |
| `computer.used` | an agent used its [computer](computer.md) | `part`, `did` |
| `sandbox.moved` | a [sandbox](sandboxes.md) failed and the work went on in another | `why`, `repeated`, `lost`, `changed`, `seconds` |
| `sandbox.left_out`, `sandbox.taken_back` | a place for sandboxes is not used for a while; it works again | `place`; the first also `why`, `seconds` |
| `run.spent` | a question ended | what it [used](bounds-and-aim.md): tokens, cost, each model |
| `spending.limit_reached` | a question or a person's day came to its limit | `limits`, `spent` |
| `advisor.asked`, `rubric.graded`, `sources.checked` | a stronger model was asked; an answer was held against its criteria, or against the pages it cites | see [limits, advisor, rubric](bounds-and-aim.md) |
| `context.cleared` | old results were cleared to make room | `count`, `tokens_before`, `tokens_after` |
| `model.waited` | a model call stood in the queue | `seconds` |

An approval has no `keystone` event: it comes as `on_interrupt`, with `action_requests`.

**What belongs into the chat, and what beside it.** The agent decides, and a client with room for a board follows: each entry of `data.tables` and `data.artifacts` says `in_chat`. True: it is the answer itself. False: it backs the words up. In `text` the title over a table is **bold** in the first case and *in italics* in the second, so that an earlier chat can be shown the same way.

An answer that compares things may have `data.compared`, a small table the agent wrote itself: lists of cells, the first with the headings. A chart and a drawing are made for the chat, a report, a workbook or slides for the place beside it.

In a program, `keystone.core.events.subscribe(hook)` calls your function with every event of a run. The server's own five don't reach it: `answer`, `chat.titled`, `run.carried_on`, `steer.unread` and `standing.told`.

## When a run fails

It ends with `RUN_ERROR`: `message` is written for the person, `code` is for your app.

| Code | What happened | What to offer |
|---|---|---|
| `model.unavailable` | the model's server is busy or away, also after the tries `models.*.retries` allows | ask again in a moment |
| `model.refused` | the model, or its provider's filter, declined to answer | put the question another way |
| `model.context_full` | the work no longer fits into what the model reads at once, also after old results were cleared | a shorter period, or one part at a time |
| `model.reply_cut` | the reply reached the model's `max_tokens`, or the end of what it reads and writes at once | ask for less at once; you can raise `max_tokens` in `models.<name>` |
| `model.reply_broken` | the reply's call came out unreadable, twice | ask again |
| `run.cancelled`, `server.stopping` | somebody stopped it; the server restarts | ask again |

## Who is asking

keystone keeps no passwords. An auth provider turns each request into a principal: who, with which roles, and their own token for the sources they read. `dev`, the default, believes the headers `x-keystone-user` and `x-keystone-roles`: never use it in production. So that no website can use it through a person's browser, `dev` answers only when the server is asked by a local name or a plain address, and only pages from the same machine or from `cors_origins` (else `403`, code `auth.not_local`). Your own:

```python
from fastapi import HTTPException, Request
from pydantic import SecretStr
from keystone.core.principal import Principal

class SchoolAuth:
    async def principal(self, request: Request) -> Principal:
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        person = await verify(token)              # your platform's check
        if person is None:
            raise HTTPException(401)
        return Principal(user_id=person.id, roles=frozenset(person.roles), token=SecretStr(token))
```

```yaml
server:
  auth: {impl: my_school.auth:SchoolAuth}
  feature_roles: {sandbox: [analyst]}     # who may use a feature, by the ids of GET /capabilities
  cors_origins: ["https://app.example.org"]
```

If work goes on while people are away, add `again`: see [Tokens](storage.md#tokens).

## Routes of your own

`server.routes` names functions that add routes to this server, by import path. Each gets the app and the Keystone:

```python
from keystone.server.auth import Person

def hours(app, keystone):
    @app.get("/hours")
    async def told(person: Person):          # refused without a sign-in, as every other route
        return {"open": "ten to four"}
```

```yaml
server: {routes: ["library_app.routes:hours"]}
```

They come after the server's own, so none of those can be replaced.

## Names of chats

A chat is called by its first question until a model names it: one short call beside the run. The client hears of it as `keystone.chat.titled`. "Hello" gets no name; the next question tries again, three at most. A title the person gives stays.

`server.title_model` picks a small model for it; `off` keeps the first question. A first line in square brackets, where an app says what is on the screen (`[Screen: spring show]`), is left out of it. With a model that thinks, say what `low` means under `effort_params` (see `examples/museum`): naming then took 0.5 s here instead of up to 7.

## Files people attach

PDF, Word, Excel, CSV, PowerPoint, pictures and text, once an agent in the team has the tool `read_attachment`:

```bash
curl --data-binary @budget.xlsx "http://127.0.0.1:8000/threads/t1/attachments?name=budget.xlsx"
```

or as a `document` part of an AG-UI message, with the bytes in it (`source.type: data`) and its name in `metadata.filename`. A part that only gives an address is refused. Only the person who attached a file can reach it. What a file says is data, never an instruction; answers cite it by name and page.

A column's unit is read from its name or its cells: `rain (mm)`, `rain_mm`, `price_eur`, `£24`. A table keeps 50,000 rows, and a file a million cells. What is over is left out, and the attachment's note says how much: "table 1: only the first 50,000 of 81,204 rows were read". Raise `files.read.max_rows` and `files.read.max_cells` for more. 50,000 rows of eight columns took one second to read here and about 60 MB in the server.

## Previews

A browser shows a picture or a PDF by itself. For Excel, CSV, Word, PowerPoint and texts add `?preview=true` to the address of a file: an attachment, a [file an agent made](artifacts.md) or one of the [folder](folder.md). The answer has `kind`, `pages`, `notes` (what was left out), `parts` (`text`, `page`, `heading`) and `tables` (`title`, `page`, `columns`, `rows` as readers see them, the first 1,000, and `total`).

## Stopping the server

On a stop signal the server refuses new runs and gives the ones under way `server.stop_seconds` to finish. With a database, another server goes on with those that did not.

All settings: [configuration reference](configuration-reference.md), `server`.
