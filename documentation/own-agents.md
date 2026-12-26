# Agents that people make

"Keep track of the Harbour and tell me at any update." The person is asked once, and from then on there is an agent that does it: with a name, its own chats, files and memory, and a place in the list of their agents.

One agent of your project stands for all of them. Theirs have some of its tools and all of its checks. What one may do never grows beyond that agent.

## Try it

```yaml
own_agents: {entry: desk}
channels: {}
agents:
  desk:
    kind: worker
    ask_user: true
    tools: [place_news, loans, make_agent, change_agent]
```

1. The person asks in a chat: *"Make me an agent that lists every Monday at 9 which books are overdue."*
2. The agent fills in what was left open. Code checks all that could fail: the name, how many there are, the tools, when it runs.
3. The person is asked **once**. The question carries everything as `own_agent`: `name`, `does`, `instructions`, `tools`, `depth`, and `jobs` with what each does (`does`), when (`runs`) and what they hear of it (`told`).
4. On a yes it is there and at work. The client gets `keystone.agent.made`.

To follow something at any time and not at set times, your project needs a [feed](standing-agents.md#news-of-something).

| Setting | Default | What it does |
|---|---|---|
| `entry` | the first entry agent | the agent that stands for all of them |
| `most` | 10 | agents a person may have |
| `instructions_chars` | 4000 | how long the instructions of one may be |
| `team` | `false` | a person can do without agents of your team ([below](#whom-a-person-does-without)) |
| `dir`, `max_files` | `var/own-agents`, 50 | where the files given to them are, and how many one may have |

`features: {own_agents: false}` switches it off.

## What holds

- **A tool it was not given is not there.** It is not offered, and a call that the model makes up is refused. Tools that only help with an answer (`calculate`, `ask_user`, `read_attachment`, memory) every one has. `team` stands for handing work to the members of `entry`, and `files` for the file tools of its `filesystem`. It never hands a question on to another agent (`hands_on_to`), which would have all of its tools.
- **Every check and approval of `entry` stays.** The person's instructions count as the person's words, not as yours: they allow nothing that needs a yes.
- **No made-up figure gets into the instructions.** They count as the person's words later, so a figure the person didn't say is refused.
- **A chat belongs to one agent.** Chats that one of theirs opens, and jobs it proposes in its chat, are its own too.
- **Deleting one** takes its jobs, its files and what it remembered. Its chats stay to be read; a question there is refused with `own_agent.gone`.
- It can't make other agents.

## Over HTTP

| Route | What it does |
|---|---|
| `GET /own-agents` | the person's: `{most, agents}`. Each has `state` and `jobs` |
| `POST /own-agents` | `{name, does, instructions, tools, depth, look, jobs}`. All of it is made, or nothing. `look` is yours: an icon or a colour, up to 80 characters |
| `GET`, `PATCH`, `DELETE /own-agents/{id}` | one of them |
| `GET /own-agents/about` | what a form needs: `tools` (`name`, `label`, `about`), `depths`, `feeds`, `most`, whether they can work by themselves (`works_alone`) |
| `POST /own-agents/when` | `{trigger}` → `{runs, next_at, warnings}`: when a job would run, in words, before it is kept |
| `POST /own-agents/try` | the fields of a draft and a `question`: it answers once. Nothing is kept, and what it would change is listed in `would` and not done. One try at a time for each person, beside `server.limits.runs_at_once` |
| `POST /own-agents/{id}/jobs` | one more job: `{goal, trigger, name, tell, asks, depth}`. Change, pause and delete it under [`/standing/{id}`](standing-agents.md#over-http) |
| `GET /own-agents/{id}/threads` | its chats |
| `GET`, `PUT /threads/{id}/own-agent` | whose a chat is; `{"agent": id}` before the first question makes it that one's |
| `/own-agents/{id}/files` | files for all its chats: list, add (`?name=`, the body is the file), read, remove |

To talk to one, choose a thread id, `PUT /threads/{id}/own-agent`, and ask at `POST /agents/{entry}`; both `PUT` and `GET` name the `entry`. `GET /threads` says in `own_agent` whose a chat is, and in `by` which agent of the project worked on its last question.

`state` is one word, the first that fits: `waits` (for the person), `trouble`, `working`, `on` (a job will run), `paused`, `ready`.

## Give them work

An agent that `directs: [own]` can hand work to them by name, with `open_thread` ([channels](channels.md)). Code tells it who they are, and points out when the person names one: a model tends to do small things itself.

## Whom a person does without

With `own_agents: {team: true}` each person can remove agents of your team for themselves:

| Route | What it does |
|---|---|
| `GET /team` | the agents that others give work to (`members`, `directs`), whom they work for, and whether they are `removed` |
| `DELETE /team/{id}` | it gets no more work for this person and doesn't answer them |
| `PUT /team/{id}` | it is back |

## Two ways of speaking

An agent that reports to a lead and is also asked by people should not talk to both alike. That is two fields of any agent, with or without `own_agents`:

```yaml
agents:
  cataloguer:
    kind: worker
    prompt: You sort books by topic.
    for_person: Answer in two or three plain sentences.     # a person asks it and reads the answer
    for_lead: Give the topics and what they rest on.         # another agent asks it
```

## From Python

```python
from keystone.own_agents import OwnAgents, OwnDraft

own = OwnAgents(ks, {"entry": "desk"})          # before the first question
made = await own.make(ana, OwnDraft(name="Late books", does="Lists overdue books", tools=["loans"]))
await own.belongs(ana, "t", made.id)            # the chat `t` is its from now on
```
