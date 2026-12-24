# Skills

A skill says how a person wants some work done: what to look at, in which order, what to leave out. They write it once,
and their agents follow it whenever it fits. It is off until the project has the section or gives an agent the tool.

```yaml
skills: {}                      # every setting has a default

agents:
  librarian:
    tools: [branch_figures, skill, keep_skill]
```

`skill` opens one; `keep_skill` lets the agent write one down. Leave the second out where people should write them
only themselves.

| Setting | Default | What it does |
|---|---|---|
| `most` | 50 | skills a person may have |
| `chars` | 6000 | how long one may be; a longer one is refused, never cut |
| `shown` | 20 | how many an agent is told of with a question, those that fit it best; it can open the others by name |
| `model` | the default model | who writes one down from a chat |

## Three ways to make one

1. **Write it.** `POST /skills` with a `name`, `when` (one sentence: when to use it) and `text` (the steps).
2. **Say it in the chat.** "Leave out the visitors. Do it like this every time I ask how a month went." The agent writes
   it down and shows it; it is kept when the person says yes. One of the same name is replaced.
3. **From a chat that went well.** `POST /threads/{id}/skill` gives a draft with the same three fields, made from what
   was asked, what was changed and the answers. It is not kept: show it, let the person change it, then `POST /skills`.

| Route | What it does |
|---|---|
| `GET /skills` | the person's skills by name, those that are off too |
| `POST /skills` | a new one; a name can be used once |
| `GET/PATCH/DELETE /skills/{id}` | one; change `name`, `when`, `text` or `on`; delete |
| `POST /threads/{id}/skill` | a draft from this chat |

The stream says when one is opened or kept: `keystone.skill.opened`, `keystone.skill.kept`, each with `id` and `name`.

## What an agent does with them

With each question the agent sees the names and the `when` of the skills that are on, not their text. It opens the one
that fits and follows it. **Write `when` with care: the agent decides by it.**

- What the person asks now wins over the skill.
- A skill allows nothing that needs the person's yes, and gives the agent no tool it doesn't have.
- A figure in it, such as a goal of 300, counts as the person's own once the skill is open: the answer may use it.
- Each person has their own. Nobody else's agents see them.
- They hold for standing agents too, since those work for their person.
- In an incognito chat they are followed, and none is kept.

## Skill, memory or an agent's own `skills:`?

| | Who writes it | What it holds |
|---|---|---|
| **A skill** | the person | how to do one kind of work |
| **[Memory](memory.md)** | the agent, from what the person says | who they are, what their words mean |
| **[A binder's](binders.md) wishes** | the person | what holds for the chats in it |
| **An agent's `skills:`** | the project, as folders with a SKILL.md | knowledge for everybody who asks that agent |

## How well it works

With a local model (qwen3.8-flash-next): 8 of 8 answers followed the skill's content, and 7 of 8 also its wish for
closing words. A skill that did not fit was left alone in all 7 runs that asked something else afterwards. Not tried: many skills that resemble each other.
