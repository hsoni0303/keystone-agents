# Requests somebody else approves

Some things are not the person's own to decide: buying, spending, a discount, time off. An agent can prepare such a request. The person who asked sends it, and somebody else approves it or sends it back with a note, the same minute or days later.

This is not the approval of a tool call ([tools](tools.md)). There, the person in the chat says yes to one call of `risk: write`, and the run waits. A request outlives its run, and its approver never sees the chat.

## Set it up

1. Describe the kinds of request in your pack's `requests.yaml` ([every field](../packs/README.md#requestsyaml)):

   ```yaml
   kinds:
     purchase:
       label: Purchase of titles
       about: asking for copies to be bought      # when an agent drafts one
       lines:
         title: {label: Title}
         copies: {label: Copies to buy, type: number, above: 0, at_most: 20, total: true}
       approvers: {roles: [head_librarian]}
       record: {label: Order number}
   ```

2. Give an agent the tool: `tools: [waiting_list, query, draft_request]`.
3. Keep them in a database (`storage:`, see [Keeping chats and runs](storage.md)). Without one they are gone when the process ends.

`examples/library` has all of it.

## What happens

```mermaid
stateDiagram-v2
    [*] --> draft: an agent drafts it
    draft --> sent: its owner sends it
    draft --> discarded
    sent --> draft: its owner withdraws it
    sent --> approved
    sent --> sent_back: with a note
    sent_back --> sent: changed, by hand or by the agent
    sent_back --> discarded
    approved --> sent_back: its approver changes their mind
    approved --> done: somebody records that it was carried out
```

What code sees to, whatever a model writes:

- **Agents only draft.** No tool sends, approves or records.
- **Nobody decides on a request of their own**, whatever roles they hold.
- **Values are copied by code** from what the agent's tools returned, and each keeps the reference it came from. A figure the model types in a field is refused unless the person said it. In a text such as the reason, a held figure it typed is cited by code, a rule's number may stand beside its source, and a day, a time or a quote must stand in what the agent holds. A list its source cut is not drafted as if it were whole.
- **An approver approves what they saw.** They give the `version` they read; if the request changed since, they get `409 request.changed`.
- **Everyone else is told it doesn't exist.** A request is seen by its owner, by those who may decide on it while it waits, and by the one who decided.
- **Each step is recorded:** who, when, the note, and what was changed from what to what.
- If the run had read pages, mail or files from outside, the request names them in `outside`: something there may be what asked for it.

When a request is sent back, the person can change it by hand or tell the agent to. The agent sees the note with the next question in that chat.

## Over HTTP

| Route | What it does |
|---|---|
| `GET /requests` | The caller's own and those waiting for them, last changed first. `show=mine`, `waiting` or `decided`; `status=`; `limit` and `after` page |
| `GET /requests/{id}` | One of them. `can` lists what the caller may do with it now, so a client shows only those buttons. `outcome` says whether it worked, once that is known |
| `PATCH /requests/{id}` | Its owner changes `title`, `reason`, `fields`, `lines` (`{"l2": {"copies": 3}}`), `left_out` (`["l3"]`) or `approver` |
| `POST /requests/{id}/send`, `/withdraw`, `/discard` | Its owner |
| `POST /requests/{id}/approve` | `{"version": 3, "note": "…"}` |
| `POST /requests/{id}/send-back` | `{"version": 3, "note": "what should change"}`; the note is needed |
| `POST /requests/{id}/record` | `{"reference": "PO-17"}`, by its owner or whoever approved it. Again corrects it |
| `GET /requests/{id}/approvers` | Whom it may be addressed to |

A drafted request reaches the client as the event `keystone.request.drafted` and in the answer's `data.requests`. Who somebody is, and their roles, come from your [sign-in](server-and-ui.md). Set `name` on the `Principal` it returns, and colleagues read that instead of the user id.

## In a program

```python
ana, eva = Principal(user_id="ana"), Principal(user_id="eva", roles={"head_librarian"})
reply = await ks.ask("Ask to buy two more copies of what readers wait for most.", user=ana, thread_id="t")
draft = reply.requests[0]["id"]
await ks.requests.send(ana, draft)

(waiting,) = await ks.requests.page(eva, "waiting")       # days later, in any process
await ks.requests.approve(eva, waiting.id, waiting.version, "Good choice.")
```

## Telling people, and naming one

```yaml
requests:
  notify: {impl: "my_app.mail:notifier"}         # notifier() -> f(request, step), called after each step a person takes
  directory: {impl: "my_app.people:directory"}   # directory() -> async f(person, roles) -> [Colleague(user_id=…, name=…)]
```

- `notify` is where you send mail or a message. It is called once and not again if it fails: the log says so, and the request stands. `GET /requests?show=waiting` is always right.
- A request goes to everyone who may approve it, or to one of them (`approver`). With a `directory`, only somebody it lists can be named. Without one, any user id can, and they still need the role when they decide.

## Reminders
```yaml
notices:
  remind: {after_days: 2, every_days: 2, most: 3, at: "09:00", every: workday}      # `{}` for these defaults
```
Who can decide on a request that nobody has decided on is reminded: one message a day at most, for all that wait, and never more than `most` about one request. It ends when the request is decided on or taken back. A kind has its own `remind_after_days` in `requests.yaml` (0: never). Days are days of the calendar where the person lives. Code writes it, and quiet hours hold.
Reminded is who is known by name: the one it is addressed to, the kind's `people`, whom the `directory` finds. Without a directory, somebody who decides by a role is reminded once they have looked into their notices while it waited.

## Did it work?
A kind may have an `outcome` ([every field](../packs/README.md#requestsyaml)): a figure that code reads when the request is sent and again when it is recorded as carried out, and a last time so many days later, each time as the person who asked. The request then says `better`, `same`, `worse`, `mixed` or `unread`, with both figures for each line, and the one who asked and the one who approved are told.
- **What can't be read is never a success.** One line that can't be told makes the whole `unread`, unless another is worse.
- It says what moved since then, not that the request was the cause.
- When nothing can be read (the tool fails, the person is signed out), it is tried every hour for a week, and then says why.
- The first figure is the one of the day it was carried out; where that could not be read, the one of the day it was sent.

## When a chat is deleted

Its drafts go with it. What was sent stays: it is somebody else's too, and no longer names the chat.

## Not built

Two approvers for one request (one after the other, or from an amount up), and passing an approved request on to another system by itself.
