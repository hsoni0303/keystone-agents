# One assistant that hands work on

A person talks with **one agent, in one lasting chat**. Small things it answers at once. Longer work it gives to other agents, each in a chat of its own, and it follows that work: it knows how it stands, passes on what the person says about it, and tells them when it has ended.

```yaml
entry: [helper, analyst]
depth:
  quick: {effort: low, limits: {model_calls: 8}}
  normal: {}
  thorough: {effort: high, words: "Look at it from several sides, and for what speaks against it."}
channels:
  tell_when_done: true
  long_work: send_on
agents:
  helper:
    kind: orchestrator
    role: assistant                 # the one agent each person has for everything
    description: The assistant of everyone who works here.
    answer: {parts: []}             # a few sentences, without tables or sections
    members: [analyst]              # whom it asks in the middle of an answer
    directs: [analyst]              # whom it gives work in a chat of its own
    tools: [visitors, open_thread, work_status, follow_up, change_work, propose_standing_agent]
  analyst:
    kind: worker
    description: Looks into the figures and writes what they say.
    tools: [visitors, costs]
```

| The person says | What happens |
|---|---|
| "How many came to the kiosk on Saturday?" | the assistant answers |
| "Analyse which place was worth its money" | it opens a chat where the analyst works, and says that this is under way. The client gets `keystone.thread.opened` |
| "Leave the kiosk out of it" | `follow_up`: the analyst is told while it works, or asked again in its chat if it has ended |
| "What's the update?" | `work_status`: how each piece stands, with its result once there is one |
| "Compare what both found" | a piece that begins `after` the other two have ended ([channels](channels.md)) |
| "What did I ask about the stalls last week? Pin it" | `read_chats` and `change_chats`, where the agent has these tools |
| "Stop that" | `change_work`. What waited for the person's yes is not done any more |
| "Pause it until Monday" | `change_work`. The job goes on by itself that day |
| nothing | when the work has ended, news in the assistant's chat says in a few sentences what came of it |

Every part works without the others. `role: assistant` gives the lasting chat; the tools can be given to any agent.

## The lasting chat

`GET /assistant` gives the client everything to show it:

```json
{"agent": "helper", "label": "helper", "thread_id": "helper", "running": null, "waiting": [], "sent_meanwhile": [],
 "messages": [{"id": "…", "role": "user", "content": "…", "at": "…"},
              {"id": "news-…", "role": "assistant", "content": "…", "at": "…",
               "news": {"id": "…", "standing": "…", "name": "…", "kind": "news", "thread_id": "…", "seen": false}}]}
```

- Ask in it with `POST /agents/{agent}` and that `thread_id`, as in any chat.
- News of [standing agents](standing-agents.md) stands between the messages at its time. The assistant is shown the last five, so "do that every Monday" after one is understood.
- The person may delete the chat. The next one has another `thread_id`, so read it from here each time.
- `?timezone=Europe/Paris` tells the person's time zone, for jobs it sets up at the first visit.
- **`DELETE /assistant` begins anew**, as if they had never met: the chat, the chats it opened to work in, its jobs, the files it wrote there and what is remembered of the person are gone for good. Agents the person made, other chats, notes and their own files stay. It answers with how many of each went: `{"chats", "jobs", "files"}`.
- One agent in a project may have the role, and people must be able to ask it (`entry`). `keystone check` says so. Without one, `GET /assistant` is a 404.

## It looks around by itself

```yaml
standing:
  looks_around: {when: {every: workday, at: "08:00"}}
```

At a person's first visit, and then at these times, it looks for the one thing they may have missed. It tells only what is worth it, and changes nothing. The person sees it among their jobs and can pause or delete it.

## It knows what is open

An app can send with each question what the person has in front of them: `forwardedProps: {"screen": {"at": "Orders", "shows": "Order 4711", "places": ["Orders", "Settings"]}}`. Then "is this one paid?" is understood. With the tool `open_screen` the agent opens one of the `places` when it is asked to; the client gets `keystone.screen.open` with the `place`.

## Longer work leaves the chat

Told in its prompt to give long work away, a model often does it in the chat all the same. With `channels.long_work: send_on` code sees to it in the lasting chat (`GET /assistant`), for the agent with `role: assistant` that has `open_thread`. In any other chat it does the work where it was asked.

- **The question asks for longer work** ("analyse …", "a report on …", "in depth"): the first tools it calls are not run, and it is told to open a chat. "Quickly" or "in two sentences" takes that back.
- **The chat was opened**: tools it calls next are held back once, so the work isn't done twice.
- **A tool that takes minutes by its nature** never runs in this chat. Slides and workbooks are marked so; mark your own with `ToolMeta(long=True)`, or `long={"kind": ["film"]}` for some values of an argument.

Its tools for work, jobs, lists, skills and attached files are always let through. The client gets `keystone.work.sent_on` for each call that was held back.

English is built in. For other languages, write in a [pack](../packs/README.md#wordsyaml) how people ask for longer work.

## Being told when it has ended

With `channels.tell_when_done: true`, code sets up one standing agent for each person ("Work that has ended") with the first piece of work. The agent that gives work away needs the tool `work_status`.

- It tells of every ending: finished, failed, stopped, or waiting for the person's answer.
- What one question asked for is told together, once the last piece has ended.
- It doesn't count towards `standing.max_per_person`. The person can pause it like any other; the agent then says that nobody will tell them.

## Handing a question on in the same chat

A quick agent can also pass a question to a thorough one that answers **in the same chat, in its place**:

```yaml
agents:
  desk:    {kind: worker, tools: [visitors], hands_on_to: [analyst]}
  analyst: {kind: worker, tools: [visitors, costs]}
```

`desk` gets the tool `hand_on` by itself. When it uses it, its run ends without an answer, and a new run of `analyst` takes the question as the person wrote it. The client gets `keystone.work.handed_on` with the `run_id`, and attaches with `GET /threads/{id}/runs/{run_id}/stream`. The chat then holds one question and one answer, and the next question goes to `desk` again.

- A person can choose it themselves: `forwardedProps: {"hand_on_to": "analyst"}`. No model is asked then.
- A question is handed on once. In a call it isn't: the person waits for somebody to speak.

## "I've started it" has to be true

An answer that says "I've started it", "I'll let you know when it's done", "I'll remember that" or "I've stopped it" goes back when no tool did so. That is the check `done`, on by itself for agents that have such a tool. It doesn't look at an agent that ends in plain text (`report: text`). A tool of your own takes part with `ToolMeta(does="starts")` (or `arranges`, `remembers`, `changes`, or a word of yours with its sentences in the pack's `words.yaml`).
