# Keeping chats and runs

Without a database everything lives in the process: a restart ends the runs, and the chats are gone. With one, they stay.

```bash
pip install "keystone-agents[storage]"
```

```yaml
storage:
  url: env:KEYSTONE_DATABASE_URL    # postgresql://user:password@host/name
```

That is all. The tables are made when the program starts. To do it yourself, set `storage.migrate: false` and run `keystone migrate`; `keystone migrate --check` only says whether the database is up to date.

## What you get

| Something happens | What becomes of it |
|---|---|
| A question or an approval waits for the person | It can be answered days later, after a restart or on another server. The first answer counts; a second is refused |
| The process dies in the middle of a run | Another server goes on with it from the last model call or tool that had ended. Neither is done again |
| It dies in the middle of an action (a tool with `risk: write`) | The action is **not** run again. The agent is told that nobody knows whether it was done, and says so |
| The database is restarted, or away for a few seconds | Runs wait and go on. What a run says is written down when the database is back. New questions get `503` meanwhile |
| You restart the server | Runs get `server.stop_seconds` to finish; the others are handed over and go on at once |
| A [request](requests.md) waits for its approver | It waits as long as it takes, and is decided once, on any server |
| Questions wait in a chat's queue | They stay, and each is started once, by whichever server is free |

## In a program

```python
ks = Keystone.from_yaml("my-project")      # with an agent that has a tool of `risk: write`
reply = await ks.ask("Send the May report to the board.", thread_id="board", user="ana")
# … days later, in another process:
reply = await ks.resume({"decisions": [{"type": "approve"}]}, thread_id="board", user="ana")
```

- A run is resumed by the person who asked: give the same `user=`.
- A run whose process died is finished with `await ks.carry_on(thread_id="board", user="ana")`. The server does this by itself.
- `await ks.close()` lets go of the database when your program ends.

## Several servers

Start as many as you like on one database, behind any load balancer: a client may reach a different one each time.

- Any server replays a run and follows one that works elsewhere.
- A server that has been silent for `server.take_over_seconds` (30) counts as gone, and another goes on with its runs. The client's stream breaks off without a last event; it attaches again with `Last-Event-ID` and reads on, with the numbers going on where they stopped. `keystone.run.carried_on` marks the place.
- A run that has lost three servers is given up with `run.cut_short`: it may be what ends them.
- Stopping, steering and answer-now reach a run wherever it works, within about half a second. A stop for a run whose server is gone is kept, and the server that takes the run over stops it.
- Attached files and files agents make lie in a folder: give the servers a shared one.

## Tokens

A person's token is never written down. When a run or a queued question goes on without a request of theirs, your auth provider can give a new one:

```python
class SchoolAuth:
    async def principal(self, request): ...

    async def again(self, person: Principal) -> Principal | None:
        """The same person with a fresh token, or None when they must sign in."""
```

Without `again`, a run that had a token ends with `run.signed_out`, and a queue waits with `paused_because: signed_out` until its person starts it. People who came without a token are not affected.

## What is stored

What people asked, the answers, the results agents held, who asked (never their token) and each run's events. The events go `server.keep_runs_seconds` after the run ended; the rest stays until the chat is deleted. Deleting it removes its messages, results, runs, queue and files; only that there was such a chat is kept, so that a late question can't bring it back. Backups are yours to clean. The same database holds what the other parts keep for each person: [memory](memory.md), [requests](requests.md), [standing agents](standing-agents.md), [channels](channels.md), [to-dos](todos.md) and [rules](rules.md), and the [agents changed while running](editing-agents.md). It is your people's data: protect the database as you would its sources.

### How large a chat gets

LangGraph saves a chat's whole state at every step of a run. When a question has ended, keystone deletes the steps and keeps the state it ended with, for the last 20 questions: that is what the next question goes on from, and what a person goes back to when they [change an earlier question](server-and-ui.md#changing-an-earlier-question). What was said, the results and the files all stay. A chat of 40 questions took 466 kB in our measurement, and 2.5 MB with every step.

`storage.keep_states` says for how many questions the state is kept. `all` keeps every step, for a graph of your own that goes back to one. A run that waits or was cut short keeps its steps until a question of the chat has ended. A chat whose graph uses LangGraph's delta channels keeps everything.

Classes of your own in a graph's state are only rebuilt from the database when you name them in `storage.checkpoint_types`: a stored chat can't make the program load anything else.
