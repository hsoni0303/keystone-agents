# Binders

A binder holds what several chats of one person should know: how the person wants to be answered, files, and what is
remembered. Every chat in it reads them. A chat is in one binder or in none.

**Channel or binder?** Use a channel to sort chats by topic; use a binder when chats should know the same things. A chat
can stand in both.

"Project" would be the usual word. In keystone a project is the folder with `keystone.yaml`, so a person's own is a binder.

## Switch it on

```yaml
binders: {}            # every setting has a default
```

| Setting | Default | What it does |
|---|---|---|
| `most` | 50 | binders a person may have |
| `instructions_chars` | 4000 | how long the instructions of one may be |
| `dir` | `var/binders` | where the files are kept |
| `max_files` | 50 | files in one binder (their size is limited under `files:`) |
| `memory` | `own` | `own`: what its chats leave is remembered for them alone; `shared`: with everything else |

Without `keystone serve`, make it in code: `Binders(keystone)`.

## Use it

```bash
curl -X POST localhost:8000/binders -H "content-type: application/json" \
  -d '{"name": "Garden show", "about": "Our stall in May", "instructions": "Answer in two sentences."}'
curl --data-binary @rules.pdf "localhost:8000/binders/$ID/files?name=rules.pdf"
curl -X PUT localhost:8000/threads/$CHAT/binder -H "content-type: application/json" -d "{\"binder\": \"$ID\"}"
```

Put the chat in before its first question, and that question reads the binder already.

| Route | What it does |
|---|---|
| `GET/POST /binders` | the person's binders; a new one |
| `GET/PATCH/DELETE /binders/{id}` | one; change `name`, `about`, `instructions`; delete |
| `GET /binders/{id}/threads` | its chats |
| `GET/POST /binders/{id}/files`, `GET/DELETE /binders/{id}/files/{file_id}` | its files |
| `GET/PUT /threads/{thread_id}/binder` | which one a chat is in; `{"binder": null}` takes it out |
| `GET/DELETE /memory/{kind}?binder={id}` and the other memory routes | what is remembered for it alone |

## What the agent gets

- **Instructions** stand after each question, marked as the person's own words. A change counts from the next question on.
  They say how to answer and allow nothing: a tool that waits for a yes still waits.
- **Files** are read with `read_attachment`, beside those of the chat; give the agent that tool. With `search` and no
  `file` it looks through all of them. A file is outside content whoever added it.
- **Memory**, with `memory:` in the project: a chat in a binder is told what is remembered everywhere and what is
  remembered in the binder; what it leaves is kept in the binder. Chats outside never see that. A chat that moves leaves
  behind what was already remembered of it.

A chat that an agent opens from a chat in a binder is in that binder too. Agents elsewhere (A2A) are not told of it.

## Deleting

`DELETE /binders/{id}` removes the binder, its files and what was remembered for it alone. Its chats stay, in no binder;
`?chats_too=true` deletes them as well. `DELETE /memory` clears everything remembered, in binders too.
