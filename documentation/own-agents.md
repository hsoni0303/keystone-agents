# Agents that people make

"Keep track of the Harbour and tell me at any update." The person is asked once, and from then on there is an agent that does it: with a name, one lasting chat, files and memory of its own, and a place in the list of their agents. It can have any job: writing letters, research, looking after customers. Working by itself at set times is only one of the things it may do.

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
| `make` | `ask` | `allow`: made at once and without a question; `never`: only people make them |
| `messages` | 12 | how many messages one question may lead to among them |
| `most` | 10 | agents a person may have |
| `instructions_chars` | 4000 | how long the instructions of one may be |
| `team` | `false` | a person can do without agents of your team ([below](#whom-a-person-does-without)) |
| `ready` | none | agents to start from ([below](#ready-made-ones)) |
| `dir`, `max_files` | `var/own-agents`, 50 | where the files given to them are, and how many one may have |

`features: {own_agents: false}` switches it off.

## Ready-made ones

An empty form is a hard start. `ready` offers agents that are filled in already; the person changes what they like and saves one as theirs:

```yaml
own_agents:
  entry: desk
  ready:
    - name: Overdue books
      does: Says every Monday which books are overdue.
      tools: [loans]
      when: {every: week, "on": [monday], at: "09:00"}
      goal: List the books that are overdue, the longest first.
      tell: always
```

`does` and `name` are needed. `label` is its trade in a word or two. `instructions`, `depth`, `look`, and `when` with its `goal` are not. `tell` is `changes` (the default) or `always`. A tool or a depth that `entry` doesn't have is an error at the start.

## Made by describing

A form with many fields is hard too. `POST /own-agents/describe` takes a person's own words, up to a whole page, and a model fills in the rest:

```json
{"text": "Someone who writes my letters to customers, short and friendly"}
```

It gives `{agent, job, question}`: the draft for `POST /own-agents`, when it works by itself if they said so, and at most one question, only when the job can't begin without the answer. Their words are kept in full as its `instructions`. Send the answer with what came back as `before`; the same route changes one that is there. Nothing is kept until you `POST` it.

## They talk to each other

With the tool `message_agent` they ask one another and the assistant, and it asks them. The message wakes the other in its lasting chat, and the answer comes back. It is not the person's word, so it allows nothing that needs a yes, and it leaves only with figures that are held.

**A group chat** is one with `members`, the ids of others: `POST /own-agents` with `{name, does, members}`. Whoever is named in a question answers; with nobody named, each in turn, and who has nothing to add stays silent.

**Watching a figure.** "Tell me when it falls below 400" makes one that looks at the figure and tells its person when it crosses their number. The figure comes from one of your tools, or with `page_figure` from a web page.

## What holds

- **A tool it was not given is not there.** It is not offered, and a call that the model makes up is refused. Tools that only help with an answer (`calculate`, `ask_user`, `read_attachment`, memory) every one has. `team` stands for handing work to the members of `entry`, and `files` for the file tools of its `filesystem`. It never hands a question on to another agent (`hands_on_to`), which would have all of its tools.
- **Every check and approval of `entry` stays.** The person's instructions count as the person's words, not as yours: they allow nothing that needs a yes.
- **No made-up figure gets into the instructions.** They count as the person's words later, so a figure the person didn't say is refused.
- **A chat belongs to one agent.** Chats that one of theirs opens, and jobs it proposes in its chat, are its own too.
- **Deleting one** takes its jobs, its files and what it remembered. Its chats stay to be read; a question there is refused with `own_agent.gone`.
- It can't make other agents. It can write to those that are there, with [`message_agent`](#they-talk-to-each-other).

## Over HTTP

| Route | What it does |
|---|---|
| `GET /own-agents` | the person's: `{most, agents}`. Each has `state`, `jobs` and `last`, the last words in its chat |
| `POST /own-agents` | `{name, does, instructions, tools, depth, look, jobs}`. All of it is made, or nothing. `look` is yours: an icon or a colour, up to 80 characters |
| `GET`, `PATCH`, `DELETE /own-agents/{id}` | one of them |
| `GET /own-agents/about` | what a form needs: `tools` (`name`, `label`, `about`), `depths`, `feeds`, `most`, whether they can work by themselves (`works_alone`), and the `ready` ones |
| `POST /own-agents/when` | `{trigger}` → `{runs, next_at, warnings}`: when a job would run, in words, before it is kept |
| `POST /own-agents/try` | the fields of a draft and a `question`: it answers once. Nothing is kept, and what it would change is listed in `would` and not done. One try at a time for each person, beside `server.limits.runs_at_once` |
| `POST /own-agents/{id}/jobs` | one more job: `{goal, trigger, name, tell, asks, depth}`. Change, pause and delete it under [`/standing/{id}`](standing-agents.md#over-http) |
| `POST /own-agents/describe` | [a draft from the person's own words](#made-by-describing) |
| `GET /own-agents/{id}/chat` | its one lasting chat, as `GET /assistant` gives that of the assistant |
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
