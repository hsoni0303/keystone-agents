# Memory

keystone can remember people across their chats: what their words mean, who they are and how they like to work, and what they asked before. It never remembers figures: those are read anew each time.

Memory is **off** until you ask for it. An empty section switches on all three kinds with their defaults:

```yaml
memory: {}
storage: {url: env:KEYSTONE_DATABASE_URL}   # without it, memory ends with the process
```

In Python: `Keystone(agents, memory={}, storage={"url": …})`.

## The three kinds

| Kind | What it keeps | How it gets there | How it is used |
|---|---|---|---|
| `meanings` | what a word means to the person: "by regulars I mean those who came three times last month" | the agent offers to keep it (`remember_meaning`) | the agent, `define` and `find_measure` read the person's meaning before the pack's |
| `profile` | short lines on who they are and how they like answers | they ask for it ("remember that I look after the north court"), or it is learned from their questions | put after each question of theirs |
| `past_chats` | each question with its answer | kept once answered | the agent looks (`recall_chats`) when the person refers to an earlier chat |

Rules that code holds, whatever the model does:

- **One's own only.** A person's memory is kept under who they are. No tool, route or setting reads somebody else's. Somebody who hasn't said who they are has no memory.
- **No figures.** A line or meaning with an amount, a share or a count is refused. A limit is allowed ("more than 30 days late", "top 10").
- **Old figures carry their day.** A number from an earlier chat is only accepted with where it is from: "37 (your chat of 3 Mar 2026)", with a note that it was so that day.
- **Learned from questions, never from answers.** What a web page, a document or the model said can't become something "known" about the person.
- **Theirs wins.** Learning never changes a line the person wrote or corrected, and never writes back one they deleted.

## Settings

```yaml
memory:
  confirm: ask              # ask | own_words (ask only about what they didn't say themselves) | never
  meanings: {most: 100}     # {enabled: false} switches a kind off
  profile:
    learn: true             # false: only what they ask to be remembered
    every: 3                # learn once this many questions have gathered
    model: small            # default: default_model
    parts:                  # what may be learned; yours replace the default ones
      person: {about: "who they are and what they look after", most: 10}
      projects: {about: "what they are working on", most: 5, days: 2}   # asked about on two days
  past_chats:
    embeddings: vectors     # a model under `models:`; without it, search is by words only
    keep_days: 365          # default: until deleted
```

**Give `past_chats` an `embeddings` model if you have one.** On 200 questions of LongMemEval, a public test set about earlier chats, search by words and meaning answered 87% right, by words alone 84%. `hits: 10` is how many earlier answers a search brings back; with 5 it was 80% and 75%.

All of them: [configuration reference](configuration-reference.md).

By default the agents people talk to have every kind, and members of a team have none. `memory: [meanings]` on an agent gives it only those named, `memory: []` none.

Learning is one model call beside the answer, never in its way. Each line it proposes must name the questions it rests on and quote the person's words in them, and code checks both: who somebody is comes from what they say of themselves, never from what they ask about. An interest or a habit counts only when it was asked about on two different days (`days:` of a part). For that, the last 40 questions stay with the profile until they are deleted.

## A notebook of the agent's own

What an agent learnt about its work ("the branch list has two rows for Harbour, count one") is no line about the person. With `notebook` each agent keeps such lines for each person, and reads them with every question, in every chat and when it works by itself:

```yaml
memory:
  notebook: {most: 30, max_chars: 300}      # off unless named
```

The agent writes with `note_down(text, line, until)`: a new line, or in place of `line`; `until` is a day after which it no longer counts. A line that the person corrected is only theirs to change. Other agents don't see it.

## What people can do

| | |
|---|---|
| `GET /memory` | their switches, and the kinds there are. The profile's items are in parts (`part`): `parts` has the name of each, as people read it |
| `PATCH /memory` `{"learn": false}` | nothing new is remembered; `{"use": false}`: nothing remembered is read |
| `GET /memory/{kind}` | what is remembered, the newest first, a page at a time |
| `POST /memory/{kind}` `{"title": …, "text": …}` | add a line, or a word with its meaning |
| `PATCH`, `DELETE /memory/{kind}/{id}` | correct or delete one |
| `POST /memory/{kind}/{id}/undo` | take back what an agent just kept: the line is as it was `before`, or gone. Answers with `item` |
| `DELETE /memory`, `DELETE /memory/{kind}` | forget everything, or one kind |
| `POST /memory/profile/changes` `{"words": "I moved to the south court"}` | see what that would change |
| `POST /memory/profile/tidy` | see how it would get shorter: lines that say the same become one, and lines that no longer hold go, each with why |
| `POST …/changes/{id}/apply`, `…/undo` | do it, or take the last one back |

**Incognito:** send `forwardedProps: {"incognito": true}` with a question (`ask(…, incognito=True)` in Python). Nothing remembered is read and nothing of the chat is kept. It holds for the chat from then on, also when later questions don't say so; `GET /threads/{id}/messages` tells whether a chat is one.

**Deleting a chat** deletes its questions and answers from memory. A line or meaning said in it stays, without the link to the chat.

In Python the same is on `ks.memory`: `items`, `remember`, `change`, `drop`, `clear`, `choose`, `propose`, `apply`, `undo`.

When an agent keeps something, the stream carries a `keystone.memory.saved` event with `kind`, `key`, `text`, `before` and `source` (who wrote it), so that your app can show it with an undo.

## Your own kind

A kind is a class with the methods it needs. This one greets people with their last question:

```python
from keystone.memory import Item, MemoryKind

class LastSeen(MemoryKind):
    async def load(self, shelf):                       # when a question comes
        return await shelf.get("last")

    def say(self, loaded, question):                   # put after the question
        return f"Last time they asked: {loaded['question']}" if loaded else None

    async def keep(self, shelf, answered, ctx):        # after an answer, beside it
        await shelf.put("last", {"question": answered[-1].question, "at": answered[-1].at.isoformat()})

    async def items(self, shelf):                      # so that the person can see and delete it
        return [Item(id=k, kind=self.name, title=v["question"], at=v["at"])
                for k, v in (await shelf.all()).items()]
```

```yaml
memory:
  kinds:
    last_seen: {impl: "my_project.memory:LastSeen"}
```

`shelf` holds this person's things of this kind and no others. `tools()` gives agents tools for it; `add`, `change` and `drop` let people edit it.

## Other libraries' memory

**Deep Agents' memory files.** The agent keeps a text file per person, reads it at the start of every chat, and edits it with its file tools:

```yaml
agents:
  clerk:
    kind: worker
    filesystem: {backend: store, changes: allow}
    middleware:
      - impl: deepagents.middleware:MemoryMiddleware
        config: {sources: [/AGENTS.md]}
```

It is simpler and freer: the agent decides what to write. keystone's rules above do not hold for that file (no check for figures, no switches, no `/memory` routes). With `changes: ask` the person approves each edit.

**Any other.** Tools of a memory library are LangChain tools: name them under `tools:`. The store is yours too: `Keystone(store=…)` takes any LangGraph store.

## Within one chat

What was read earlier in the same chat is not memory: `recall` brings results back, while they are still current. See [the configuration reference](configuration-reference.md) under `context`.

## For some chats alone

Chats in a [binder](binders.md) keep what they leave there: `GET /memory/{kind}?binder={id}`. They read that and what is remembered everywhere. `DELETE /memory` clears both.
