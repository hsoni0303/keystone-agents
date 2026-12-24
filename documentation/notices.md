# What happened while a person was away

A question that ends after the tab is closed, a request that waits for a decision, an item an agent suggests, what a
standing agent found: the server keeps one list of all of it for each person, seen or not, and hands each entry to your
own push or mail. It is off until the project has the section.

```yaml
notices:
  deliver: {impl: "myapp.mail:make"}      # your push or mail; leave it out and there is only the list
```

| Setting | Default | What it does |
|---|---|---|
| `deliver` | none | `make()` gives a function (plain or async) that is called with each notice and its person |
| `keep_days` | 90 | how long a notice is kept |
| `breaks_through` | `[brief]` | what is sent in a person's quiet hours too, by `kind` or `kind.what`: `[brief, standing.trouble]` |
| `remind` | none | remind who can decide on a request that waits: see [requests](requests.md#reminders) |

```python
def make():
    async def send(notice, person):
        await push.to(person.user_id, title=notice.title, body=notice.text, link=notice.chat)
    return send
```

## What is told

| `kind` | `what` | When | `waits` |
|---|---|---|---|
| `chat` | `finished`, `failed` | a question ended and nobody saw it end | |
| `chat` | `answer` | it waits for the person's answer or approval | yes |
| `request` | `decide` | a request was sent to them | yes |
| `request` | `approved`, `sent_back`, `done` | a colleague did that with one of theirs | `sent_back` |
| `request` | `remind` | a request still waits for their decision | yes |
| `request` | `outcome` | whether a request of theirs, or one they approved, worked | |
| `todo` | `accept`, `check` | an agent suggested an item, or said how the work on one went | yes |
| `standing` | `news`, `question`, `trouble`, `paused` | a standing agent told something | `question`, `paused` |
| `brief` | `brief` | the [brief](brief.md) of the day | |
| `several` | `several` | only in `deliver`, never in the list: what happened in their quiet hours, together (`notice.together`) | if one does |

- Whoever follows a question to its end, or comes back to it within two seconds, is not told of it.
- An incognito chat is never told of. Nor is a question asked in a chat app or by another agent: its answer goes there.
- **What was answered is not in the notice**, only the chat's title: a notice leaves by mail or push.
- What is dealt with counts as seen: the request is decided on, the item accepted, the chat's next answer watched.
- Each thing is told once. A notice goes when its chat is deleted.

## Use it

| Route | What it does |
|---|---|
| `GET /notices`, `?unseen=true` | the list, the newest first, in pages |
| `POST /notices/seen` | `{"ids": [...]}`, or nothing for all of them |
| `GET /notices/stream` | each as it comes, as a `keystone.notice.told` event; `Last-Event-ID` goes on where it stopped |

**Which list for what?** `GET /waiting` is what the person has to do now, read from where it lives. `GET /notices` is
what happened, seen or not. `GET /standing/news` is the part of it that standing agents told, with what moved: marking
it seen in one place marks it in the other.

## How it goes out

A person chooses with the setting `notify` ([what a person sets](preferences.md)): `all`, `waiting` (only what they have
to do) or `none`. The list is the same whatever they choose. A failed delivery is logged and not tried again.

What standing agents tell goes out here too, unless the project has `standing.notify` of its own.

A request goes to people by role. Give `requests.directory`, and the ones who hold the role are told at once. Without
it nobody here knows who they are: they find it in their list when they look, and nothing is sent.

An item whose day has come is in `GET /waiting` and makes no notice; it is in the [brief](brief.md).

## Quiet hours
A person says when nothing is sent to them: `PATCH /preferences {"values": {"quiet_hours": "22:00-07:00", "quiet_days": ["sunday"]}}`; `none` for no hours. The project may set both for who set none (`preferences.quiet_hours`, `preferences.quiet_days`).

- What happens then is **in the list at once**. When the hours end it goes to `deliver` as one notice of the kind `several`, with all of them in `together`. What the person has seen meanwhile, or what is dealt with, is not sent.
- The hours are on the person's own clock, also when clocks change.
- What is sent all the same is the project's to say (`breaks_through`). No model decides it.
- Of several servers one sends.
