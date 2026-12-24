# Standing agents

A person asks for something once, and it is done from then on: "check every Monday how many loans are overdue, and tell me when it changed". That is a **standing agent**: a question in the person's words, one of your entry agents to answer it, and a trigger that says when. It runs by itself, as that person, and tells them only when there is something to tell.

It is not a new kind of agent. Everything your agent has (tools, checks, citations) works as in a chat.

## Try it

`examples/library` has it switched on. Any project gets it by giving an agent the tool:

```yaml
entry: [librarian]
agents:
  librarian:
    kind: worker
    tools: [overdue_loans, propose_standing_agent]
storage: {url: env:KEYSTONE_DATABASE_URL:-}   # without a database they are gone when the process ends
```

```bash
keystone serve -p examples/library
```

1. The person asks in a chat: *"Check every Monday morning how many loans are overdue, and tell me when it changed."*
2. The agent proposes it. The client gets the event `keystone.standing.proposed` with the id. **Nothing runs yet.**
3. The person confirms: `POST /standing/{id}/confirm`. No tool can do that.
4. On Mondays at 08:00 the librarian answers the question in a chat of its own. The first answer is told, so the person knows it works. After that it is quiet until a figure moved.
5. What it told is at `GET /standing/news`.

A person can also set one up without an agent, with `POST /standing`.

## When it runs

| `kind` | Settings | Runs |
|---|---|---|
| `schedule` | `schedule: {every: week, on: [monday], at: ["08:00"], timezone: Europe/London}` | at set times: every `day`, `workday` (every day but the pack's `weekend`), `week` (with `on`), `month` (with `day`: 1 to 31 or `last`) or so many `minutes`. Without a `timezone` it is UTC |
| `once` | `at: "2027-01-08T09:00:00+00:00"` | one time: a reminder, or work for later |
| `band` | `figure`, and `above` or `below` | when a figure crosses a line. Again only after it was back |
| `list_change` | `rows`, `key` | when a list has new entries |
| `new_mail` | `account`, and `sender`, `containing` or `matters` | when such mail comes. Needs [`connectors:`](connectors.md#tell-me-when-such-mail-comes) |

- `band` and `list_change` look every hour, or as `look` says (a schedule).
- **A look costs no model call.** Code reads the figure again with the same tool and arguments as in the chat, as the person. "This month" is worked out anew each time.
- A list whose source cuts it can't be watched: new entries could not be told from old ones.
- **Clock changes:** a time that is skipped in spring happens an hour later that day; one that comes twice in autumn happens once.
- **A server that was off:** what was missed happens once, late, not once for each time missed.
- **Several servers** with one database share the work. Each run starts once, and when a server dies another one takes its run over.

## Where it reports

Each standing agent works in a chat of its own. Give it a [channel](channels.md) and that chat stands there: *"Check every day how many loans are overdue, and report it in Loans"*, or `channel` in `POST /standing` and `PATCH /standing/{id}` (`null` takes it out). `GET /standing/news` names the channel of each entry.

## Pause everything

| Route | What it does |
|---|---|
| `POST /pause` | pauses all of the person's standing agents. Work that goes on now is finished; a run that hasn't begun is dropped |
| `POST /pause` with `{"stop": true}` | also stops work that goes on now, in the chats of standing agents and in those that agents opened. The person's own questions go on |
| `POST /resume` | goes on with those that `POST /pause` paused, from now on. One that the person had paused by itself stays paused |

## What it may not do

Nobody is there to say yes at three in the morning, so code holds these back in the whole team, whatever a model writes:

- tools that ask the person (`ask_user`), tools that wait for approval, and tools of `risk: write` or `kind: action`. They are not offered, and a call the model makes up is refused.
- drafting requests, mails and events, unless the person allows it with `drafts: true`. A draft waits for them like any other.
- proposing further standing agents.
- figures from its earlier runs. Every figure it gives is read in this run.

The agent says instead what should be done, and which reading it took where something was open. A tool of your own that needs a person says so with `ToolMeta(needs_person=True)`.

Teams with a `graph` or `remote` member may not work by themselves: nothing here can hold back a graph that keystone did not make. If you know that it only reads, name the entry agent in `standing.agents`.

## What the person is told

Code decides, not the model. It compares each figure the answer cites with the same figure as the person last knew it. "The same" means read in the same way: same tool, arguments and place, and rows by their key.

| `why` in the news | |
|---|---|
| `moved` | a cited figure is another one: `overdue loans: 7, up by 3 (it was 4)`. The name is the one in the tool's `ToolMeta(meanings={"count": "overdue loans"})`, else the field's |
| `new` | the answer cites something no run read before |
| `fired` | its line was crossed, its list has new entries, its one time came |
| `first`, `asked` | its first run; the person pressed "run now" |
| `always` | the person wants to hear each time (`tell: always`) |
| `drafted`, `made` | it drafted a request, a mail or an event, or made a file |
| `nothing to compare` | the answer rests on no figure at all |

Everything else is quiet. The run and its answer are still listed, with `told: false`.

**A run that fails is never told as news.** It is tried again (`tries`), and then the person reads what went wrong in the code's words (`kind: trouble`). For a scheduled run that is after three in a row, since the next one comes anyway. An empty answer counts as a failure.

## The same answer with new figures

A daily check often gives the same few sentences with other figures. With `repeat: true` the agent works it out once. From then on code makes the same calls, puts the new figures into the same words and checks the answer, without a model:

> 12 loans are overdue. The longest is out for 9 days, with Ben.
>
> 15 loans are overdue. The longest is out for 30 days, with Cleo.

The words must hold whatever the figures say, so an answer is kept for this only when all of it does:

- **Every figure comes from a tool that code may call again.** Dates move along: "last week" stays last week. A row is found again by its name, or by its place when the list was ranked: "the most are at *whoever is first today*".
- **Nobody is left out.** If the answer names every row of a list and the list now has other rows, the agent answers again.
- **A comparison is stated as a claim** ("Harbour has the most"). Code tests it every time.
- **Nothing else in it depends on today's figures.** A model reads the answer once when it is kept, and looks for an untested comparison, a judgement, a cause or an advice.
- **It went out without a remark**, and it made no file, draft or request.

The agent does the work itself again when something can't be read, a claim no longer holds, or you changed its goal or anything about the agent. It is told why its last answer could not be repeated, and its new one is then the one that is. A question that the person asks in its chat always goes to the agent.

`GET /standing/{id}` shows what is repeated, so that a client can show it to the person:

```json
"repeats": {"on": true, "ready": true, "says": ["[count] loans are overdue."], "reads": ["overdue"],
            "dates": [], "why_not": null}
```

`dates` are days that stay as they are. `why_not` says why the agent last had to do the work itself. In the list of runs, `by` is `code` or `agent`.

It is off by default. Switch it on for a figure that is looked at often, and leave it off where the person wants to read what the figures mean.

**How well it works.** We asked for the overdue loans of a made-up library, in all and at each branch, on several days:

- In 6 of 6 runs with a live model, code took over after two to four answers of the agent, and gave the right new figures. When a new branch then appeared, the agent did the work itself again, as it should.
- The first answers were mostly turned down for a remark that doesn't last ("every loan has a branch"). The agent is told, and leaves it out.
- The model that reads an answer before it is kept judged 19 made-up answers, three times each, in English and German: all 57 verdicts were right.

This was one question about one library. If `why_not` keeps naming the same sentence, say in the goal what the answer should hold and what not.

## Signed in at three in the morning

Tokens are never stored. If your sign-in gives none (a user id is enough for your tools), there is nothing to do. If it gives one, tell keystone how to get a fresh one for somebody who isn't there:

```python
class OurSignIn:
    async def principal(self, request) -> Principal: ...

    async def again(self, person: Principal) -> Principal | None:
        """A fresh token for this person, or None when they must sign in."""
        token = await exchange_token_for(person.user_id)
        return person.model_copy(update={"token": SecretStr(token)}) if token else None
```

This is the same `again` that lets another server take a chat's run over. Without it, setting up a standing agent is refused at once and says why. When it gives `None` later, the standing agent waits, the person is told once, and it goes on by itself when they are back. If they may not use the agent any more, it stops and says so.

## Settings

```yaml
standing:
  agents: [librarian]        # who may work by themselves (default: the entry agents)
  max_per_person: 20
  max_running: 4             # at once, over all servers
  min_minutes: 15            # the shortest time between two looks
  moved_by: 0.05             # tell only what moved by 5% or more (default: any move)
  tries: 3
  tell_failures_after: 3
  run_minutes: 30
  keep_days: 90
features: {standing: false}  # switches all of it off
```

`keystone check` finds a trigger or `notify` that can't be imported, an agent that isn't there, and an agent that proposes what could never run. Runs of standing agents use the background class of the model queue, so people who are waiting go first.

## Over HTTP

| Route | |
|---|---|
| `GET /standing` | the caller's own. `can` lists what they may do with each now |
| `POST /standing` | `{"name", "goal", "trigger": {"kind": …}, "entry", "tell", "drafts", "repeat", "channel"}`. It works from then on |
| `GET`, `PATCH`, `DELETE /standing/{id}` | deleting stops a run it works on; its chat stays |
| `POST /standing/{id}/confirm`, `/pause`, `/resume`, `/run` | `/run`: now, whatever its trigger says |
| `GET /standing/{id}/runs` | when, why, what moved, whether it was told, and whether the agent or code gave the answer |
| `GET /standing/news?unseen=true`, `POST /standing/news/seen` | what the person was told; mark it as read, all of it or the `ids` given |
| `GET /standing/news/stream` | the same as it comes: `keystone.standing.told` events, from `Last-Event-ID` on |

To watch a figure from an answer ("keep an eye on this"), name the chat and the reference: `{"kind": "band", "figure": {"thread_id": "t", "ref": "p1.count"}, "above": 5}`. How to read it is taken from what the chat holds, never from the request.

Its chat is an ordinary one, in the list of chats: the person can read it, follow a run, stop it and ask on. A standing agent that isn't yours is a 404.

## In a program

```python
from keystone.standing import Clock, Standing

standing = Standing(ks)                       # before the first question, so that agents can propose
mine = await standing.create(ana, {
    "name": "Overdue loans", "goal": "How many loans are overdue?",
    "trigger": {"kind": "schedule", "schedule": {"every": "week", "on": "monday", "at": "08:00"}}})
clock = asyncio.create_task(Clock(standing).watch())      # `keystone serve` has its own
...
for news in await standing.news(ana, unseen=True):
    print(news.name, news.text, [m.words() for m in news.moved])
```

In tests, give it a clock of your own, and nothing sleeps:

```python
standing = Standing(ks, now=lambda: now)
await clock.tick()       # look at what is due
await clock.settle()     # until its runs have ended
```

A `Standing` made before `create_app(ks, …)` is the one the server uses.

## Yours instead of ours

**Mail or push.** With [`notices:`](notices.md) on, news is in that list too and goes out through `notices.deliver`, unless you set `standing.notify`. `notify` is called with each piece of news and its standing agent. The news is listed either way, and a mail that fails doesn't stop anything.

```yaml
standing: {notify: {impl: "library_app.telling:make"}}
```

```python
def make():
    async def notify(news, agent):
        await send_mail(agent.person["person"]["user_id"], subject=news.name, text=news.text)
    return notify
```

**A trigger.** A subclass of `Trigger`: its fields are its settings, `check` says what it saw. What it puts in `seen` it gets back at the next look. `Cause.about` takes the places of what fired it; a tool of yours that finds them among others can mark them (`unattended(ctx).about`), so that the agent doesn't take old for new.

```python
from keystone.core.display import DEFAULT_DISPLAY, Display
from keystone.standing import Cause, Look, Seen, Trigger

class NewScans(Trigger):
    """New files in the scanner's folder."""

    kind = "new_scans"

    def words(self, display: Display = DEFAULT_DISPLAY) -> str:
        return "when the scanner has new files"

    async def check(self, look: Look) -> Seen:
        names = sorted(p.name for p in Path("/srv/scans").iterdir())
        new = [n for n in names if n not in look.seen.get("names", [])]
        fired = Cause(kind=self.kind, words=f"New scans: {', '.join(new)}.") if new and not look.first else None
        return Seen(next_at=look.now + timedelta(minutes=10), seen={"names": names}, fired=fired)
```

```yaml
standing: {triggers: {new_scans: "library_app.triggers:NewScans"}}
```

`display` holds the project's formats and words, for `words` and for `look.display` in `check`. Its settings come from the person who sets it up, so check them as you would any input. `look.read(recipe)` reads a held figure again as that person.

**Where they are kept:** `Standing(ks, store=…)` takes any `StandingStore`. **Who may, and as whom:** `rules=Rules(person=…, may=…)`. **How a run is worked on:** `Clock(standing, runner)` takes any `Runner`.

A question whose answer should come with everything else in the morning, and not in a chat of its own, is a section of the [brief](brief.md).
