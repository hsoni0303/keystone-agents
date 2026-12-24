# How much one person may ask

So that one person, or a loop in somebody's script, doesn't take the server from the others. Nothing is limited until
the server says so.

```yaml
server:
  limits: {requests_per_minute: 240, runs_at_once: 4}
```

| Setting | Default | What it does |
|---|---|---|
| `requests_per_minute` | any number | requests a person may send, of any kind. They can come all at once; after that one goes on each time its share of a minute has passed |
| `runs_at_once` | any number | questions of one person that are worked on at the same time, in all their chats together |

One too many is answered with `429`, `Retry-After`, and what to do:

```json
{"detail": {"code": "request.too_many", "reason": "you may send 240 requests a minute", "fix": "wait, and send it again", "most": 240}}
```

| Code | When |
|---|---|
| `request.too_many` | too many requests; `Retry-After` says to the second when the next one goes on. A refused request doesn't count |
| `run.too_many` | as many questions work as may; the question was not asked |

- **With a database all servers count together.** Without one each server counts for itself.
- A queued question is not refused: it waits, and starts when one of the person's others ends.
- What a standing agent does is never refused, but it counts: a person with two at work has two fewer to ask.
- A question that waits for the person's answer is not at work and doesn't count. Answering it does.
- In a chat app the person is told that the agent is still busy.
- An open stream is one request, however long it stays open. A page that looks for news every two seconds sends 30 a
  minute: follow `GET /notices/stream` instead, or allow for it.
- While the database is away requests are not counted, and nobody is refused for it.

These count what is asked, not what it costs. Without a sign-in of yours everybody is the same person, and shares the limits. Requests without a person (`/health`, `/ready`, a small web app's page at `/pages/…`, a shared chat that anyone may
read) are not counted: limit those by address in the proxy before the server, which sees the real one.
