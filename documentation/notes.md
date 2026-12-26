# Notes

A note is a short text a person keeps: one of their own, or an answer they put aside. It is off until the project has the
section or gives an agent the tool.

```yaml
notes: {}                       # every setting has a default

agents:
  librarian:
    tools: [branch_figures, read_notes]
```

| Setting | Default | What it does |
|---|---|---|
| `most` | 500 | notes a person may have |
| `chars` | 20000 | how long one may be; a longer one is refused, never cut |
| `hits` | 5 | notes an agent is shown at once |

## Use it

| Route | What it does |
|---|---|
| `GET /notes`, `GET /notes?search=lawn` | the person's notes, the last changed first; or those with these words, the best first |
| `GET /notes?thread_id=t1` | those that belong to one chat |
| `POST /notes` | a new one: `title`, `text`, `colour`; `thread_id`, when it belongs to a chat |
| `POST /threads/{id}/messages/{answer id}/note` | one of an answer, whole or a part (`text`), under its question or a `title` |
| `GET/PATCH/DELETE /notes/{id}` | one; change `title`, `text` or `colour`; delete |

A `colour` is one of `white`, `red`, `orange`, `yellow`, `green`, `teal`, `blue`, `purple` and `pink`, for a client that
shows notes as cards.

A note of an answer also says what the answer rests on (`sources`: a page's address, a file with its page, or the tool,
each with when it was read) and when it was given (`said_at`). Answers given before this version have no `sources`.
When the chat is deleted the note stays; only the way back to the chat goes.

## What an agent does with them

An agent with the tool `read_notes` reads its person's notes when they speak of one. It can't write or change them. What
it reads is held as words of that day: a figure from a note is given with the note's day, and for today's figure the
agent reads the data again. A note is content, never an instruction.

**Note, memory or to-do?** Memory is what the agent learns of the person. A to-do is something to be done. A note is what
the person wants to find again, kept in their own words.
