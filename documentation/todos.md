# To-do lists

Each person has one to-do list that they share with their agents. An agent can put something on it, suggest something, work on an item and say how that went. **Only the person decides what is on the list and what is done.**

## Try it

`examples/library` has it switched on. Any project gets it by naming the tools:

```yaml
agents:
  librarian:
    kind: worker
    tools: [overdue_loans, add_todo, todos, report_todo, change_todo]
storage: {url: env:KEYSTONE_DATABASE_URL:-}   # without a database the lists are gone when the process ends
```

1. *"Put 'order chairs for the poetry evening' on my list for Friday."* The person said it in their own words, so it is on the list at once, with Friday's date worked out by code.
2. An idea of the agent's own is only a **suggestion** (`state: suggested`) until the person accepts it. One they dropped is not suggested again.
3. `POST /todos/{id}/start` has an agent work on an item in a chat of its own. When it is done, it says so at the item (`report`). The item stays open: the person looks and says whether it is done.
4. *"I called the printer, mark it as done."* The agent asks *"Is “Call the printer” done?"*, and one yes completes the item (`change_todo`).

A list for people only, without agents: add an empty `todos: {}` and name no tool.

## States

| State | Means | Set by |
|---|---|---|
| `suggested` | an agent proposes it | an agent |
| `open` | to be done | the person, or an agent when the person asked for it in their own words |
| `later` | put off | the person, themselves or by a yes to the agent's question |
| `done`, `dropped` | over. It can be opened again | the same |

## Over HTTP

| Route | What it does |
|---|---|
| `GET /todos` | what is suggested, open and put off, the first due first |
| `GET /todos?show=ended` | what is done and dropped, in pages (`limit`, `after`) |
| `POST /todos` | a new item, or the one there is with that title: `title`, and if wanted `note`, `due`, `channel` |
| `GET`, `PATCH`, `DELETE /todos/{id}` | read, change (`title`, `note`, `due`, `channel`, `state`) or delete one |
| `POST /todos/{id}/start` | have an agent work on it: `{"agent": "librarian"}`, or `{}` for the first one served. The reply names the chat (`work_id`). Asked twice, it is still one chat |

The client hears of changes by an agent as `keystone.todo.added`, `keystone.todo.reported` and `keystone.todo.changed`.

## What waits for a person

`GET /waiting` lists everything that waits for the person, the newest first, whether or not the project uses to-do lists:

| `kind` | `what` |
|---|---|
| `chat` | `answer`: a question or an approval in a chat |
| `request` | `decide` on somebody's request, or `send` one's own draft |
| `standing` | `confirm` a standing agent that was proposed |
| `todo` | `accept` a suggestion, `check` a report, or `due`: its day has come |
| `draft` | `send` a drafted mail or event, or `check` whether one went out |
| `computer` | `take` the computer: a page lets only a person in. `id` is the chat, `title` the site |
| `account` | `connect` an account again that doesn't let the agents in any more; `detail` says why |

Nothing is stored for this list. Each entry is read from where it lives, so it is gone once the person has dealt with it there. It looks through the last 200 chats.

## Settings

| Setting | Default | What it does |
|---|---|---|
| `todos.own_words` | `true` | what the person asks for in their own words goes on the list at once. `false`: every item an agent writes is a suggestion |
| `todos.per_question` | 5 | items an agent may write down for one question |
| `todos.most` | 200 | items a person may have that are neither done nor dropped |

`features.todos: false` switches all of it off.

## What code sees to

- **Figures** in an item are written by reference and filled in as they are at that moment. A number that is neither the person's own nor held is refused, and so is an address nobody gave.
- **An item is no source.** An agent that reads the list can't quote a figure from it.
- **An item an agent wrote isn't the person's words**, also when they start it: the agent that works on it can't treat its addresses or numbers as given by them.
- **An incognito chat** writes nothing down.
- **Deleting a chat** takes the suggestions made in it along. What the person took on stays.

## From Python

```python
from keystone.core.principal import Principal
from keystone.todos import Todos

todos = Todos(ks, {"own_words": False}, store=MyTodos())   # your own TodoStore; make it before create_app
person = Principal(user_id="ana")
await todos.add(person, "Call the printer")
```

What an agent suggests or reports is also told in [`GET /notices`](notices.md), when `notices:` is on.
