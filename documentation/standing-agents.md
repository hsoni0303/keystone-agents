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

An agent with `make_agent` as well sets up reminders and single jobs here. For something to be watched it makes [an agent of the person's](own-agents.md) in its place, which keeps the matter and can be asked about it.

`standing.from_chat` says what happens with what a person asks for in a chat: `ask` (the default) waits for their yes, `allow` starts at once, `never` sets nothing up. What the agent thought of itself always waits.

## When it runs

| `kind` | Settings | Runs |
|---|---|---|
| `schedule` | `schedule: {every: week, on: [monday], at: ["08:00"], timezone: Europe/London}` | at set times: every `day`, `workday` (every day but the `weekend` and the `closed` days in the pack's `calendar.yaml`), `week` (with `on`), `month` (with `day`: 1 to 31 or `last`) or so many `minutes`. Without a `timezone` it is UTC |
| `once` | `at: "2027-01-08T09:00:00+00:00"` | one time: a reminder, or work for later |
| `band` | `figure`, and `above` or `below` | when a figure crosses a line. Again only after it was back |
| `list_change` | `rows`, `key` | when a list has new entries |
| `new_mail` | `account`, and `sender`, `containing` or `matters` | when such mail comes. Needs [`connectors:`](connectors.md#tell-me-when-such-mail-comes) |

| `updates` | `names`, `feed` | at [any news](#news-of-something) of what the person named. Needs a feed of yours |
| `webhook` | none | when [another system calls](#woken-by-another-system) |

- `band` and `list_change` look every hour, or as `look` says (a schedule).
- **A look costs no model call.** Code reads the figure again with the same tool and arguments as in the chat, as the person. "This month" is worked out anew each time.
- A list whose source cuts it can't be watched: new entries could not be told from old ones.
- **Clock changes:** a time that is skipped in spring happens an hour later that day; one that comes twice in autumn happens once.
- **A server that was off:** what was missed happens once, late, not once for each time missed.
- **`depth`** names a step of the project's [`depth:`](bounds-and-aim.md#how-deep-to-look) for each of its runs.
- **What happened goes before what a clock starts:** runs of `schedule` never take the last place of `max_running`.
- **Several servers** with one database share the work. Each run starts once, and when a server dies another one takes its run over.

### News of something

"Keep me up to date on the Harbour" names no time and no figure. For that you give keystone a **feed**: code of yours that says what there is on a name.

```yaml
standing:
  feeds:
    town: {impl: "library_app.feeds:Town"}
  most_a_day: 8          # runs that news starts for one standing agent in a day
```

```python
from keystone.core.standing import StandingError
from keystone.standing import Update, Updates

class Town:
    async def read(self, person, names) -> Updates:
        if unknown := set(names) - set(PLACES):
            raise StandingError(f"there is no place '{unknown.pop()}'")       # it is not set up, and the person reads why
        return Updates(items=[Update(about="Harbour", key="harbour 2026-06-01 closed", text="The pier is closed.")],
                       again=timedelta(minutes=15))
```

- Give everything of the last days each time. keystone remembers what was told, by `key`. No model is called for a look.
- **Each thing is told once**, and again only at a higher `level` than it was told at.
- What comes after `most_a_day` is told together later. Only what is `pressing` comes at once.
- What is there when the person sets it up is not news.
- `outside=False` says that the texts are your own words; otherwise the agent reads them as text from outside.
- A live source need not wait for the next look: `await standing.wake(person, "updates")`.

### Woken by another system

With `standing: {webhooks: true}` a person can give a standing agent the trigger `{"kind": "webhook"}`. `GET /standing/{id}/hook` gives its `path` and a `secret`; `POST` there makes a new secret, and the old one counts no more. Calls are signed as [Standard Webhooks](https://www.standardwebhooks.com) says, so its libraries can send them:

```python
id, at, body = "msg_1", str(int(time.time())), b'{"shelf": 7}'
key = base64.b64decode(secret.removeprefix("whsec_"))
sign = base64.b64encode(hmac.new(key, f"{id}.{at}.".encode() + body, hashlib.sha256).digest()).decode()
httpx.post(url + path, content=body, headers={
    "webhook-id": id, "webhook-timestamp": at, "webhook-signature": f"v1,{sign}"})      # 202
```

A call starts the run that the person set up and nothing else. What it sends counts as text from outside. The same `webhook-id` counts once, a call more than five minutes old is refused, and the body may have 64 KB. Answers: 401 `hook.unsigned`, 404 `hook.off`, 409 `hook.not_now` (paused, or too many wait). Agents can't propose this trigger.

### Look first whether it can work

`needs` says what must be there before a run, so that none is spent on a report that something was missing:

```json
{"needs": ["page: https://example.org/programme", "account: google"], "if_missing": "retry"}
```

`page` asks whether the address answers, `account` whether the person is still signed in there. Checks of your own go under `standing.needs` (`{impl}` that gives `async (person, what) -> str | None`: what is missing, in words). At most five.

`if_missing` is `tell` (the default: once for the same trouble), `skip`, or `retry`: three more looks, a quarter of an hour apart, then it tells.

## Try it out

With `standing: {try_run: true}` there is `POST /standing/{id}/try`, also for one that is only proposed. It works once now. What it reads is real; what it would change, send or write down is noted and **not done**:

```json
{"would": [{"tool": "send_reminder", "args": {"reader": "Mira", "title": "Tide Tables"}, "asks": true}],
 "more": false, "report": "It would have done one thing. It was not done: …", "text": "…", "error": null}
```

`report` is written by code from that list. `asks`: it would have asked the person first. The chat is gone afterwards, and nothing is remembered. A tool of yours that needs no approval but leaves something behind says so with `ToolMeta(lasting=True)`.

## Where it reports

Each standing agent works in a chat of its own. Give it a [channel](channels.md) and that chat stands there: *"Check every day how many loans are overdue, and report it in Loans"*, or `channel` in `POST /standing` and `PATCH /standing/{id}` (`null` takes it out). `GET /standing/news` names the channel of each entry.

## Pause everything

| Route | What it does |
|---|---|
| `POST /pause` | pauses all of the person's standing agents. Work that goes on now is finished; a run that hasn't begun is dropped |
| `POST /pause` with `{"stop": true}` | also stops work that goes on now, in the chats of standing agents and in those that agents opened. The person's own questions go on |
| `POST /resume` | goes on with those that `POST /pause` paused, from now on. One that the person had paused by itself stays paused, and so does one that can't go on, as its time has passed: `trouble` says why. What happened during the pause is not told, unless the trigger `catches_up` |

## What it may not do

Nobody is there to say yes at three in the morning, so code holds these back in the whole team, whatever a model writes:

- tools that ask the person (`ask_user`), tools that wait for approval, and tools of `risk: write` or `kind: action`. They are not offered, and a call the model makes up is refused.
- drafting requests, mails and events, unless the person allows it with `drafts: true`. A draft waits for them like any other.
- proposing further standing agents.
- figures from its earlier runs. Every figure it gives is read in this run.

The agent says instead what should be done, and which reading it took where something was open. A tool of your own that needs a person says so with `ToolMeta(needs_person=True)`.

### Let it ask

With `asks: true` it may ask its person after all, also whether it may do what needs their approval:

1. The run stops where it asks and waits, up to `answer_hours`. The person gets a notice (`question`), and the chat stands in `GET /waiting`.
2. They answer in its chat like any other question. The run goes on from there, and its result is compared and told as always.
3. Without an answer the run ends, and the next one comes as planned.

It holds no place among `max_running` while it waits, and no other run of it starts. A tool that changes something without waiting for approval stays held back, and a [standing rule](rules.md) that allows a tool without asking doesn't count here: with nobody there, it always asks.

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

With `pause_unread: 10` a standing agent whose last ten pieces of news nobody looked at for `unread_days` (5) pauses and says so (`why: unread`). Resuming it is one click. `keep: true` on a standing agent rules that out. Opening its page counts as looking when your app says so: `POST /standing/{id}/seen`.

**Fewer like this.** With `standing: {fewer: true}` a person can say under a piece of news that they want fewer of its kind: `POST /standing/news/{id}/fewer`, with a `note` if they like. The agent leaves such things out from then on, and says nothing when nothing else is new. `not_wanted` on the standing agent lists them; `DELETE` on the same path takes one back.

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

## While you were away

`GET /activity?since=2026-06-01T18:00:00Z` answers what a person asks when they come back:

| Field | |
|---|---|
| `done` | runs of standing agents and work in chats that agents opened, since then: how it ended, why it ran, what moved |
| `working` | the same, going on now |
| `coming` | what runs next, and when |
| `waiting` | what waits for the person, as in `GET /waiting` |

The app says since when: it knows when its person last looked. Without `since` it is a day.

`GET /did` is the whole list, a page at a time (`limit`, `after`): what was done for the person and why. `kinds=run|paused|chat|remembered` picks some. Runs that told nothing are folded into one entry that says how many (`quiet`) and `since` when. Private chats are left out.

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

A sign-in without tokens works without `again`, but then with the roles the person had when they set the agent up or last resumed it: whoever lost a role since keeps it there. Give your provider `again` for that too, and let it read the roles anew.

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
  answer_hours: 72           # how long a run that asked waits
  pause_unread: 10           # stop what nobody reads (default: never)
  unread_days: 5             # and only after so many days
  try_run: true              # people can try one out (default: off)
  fewer: true                # "fewer like this" under its news (default: off)
  webhooks: true             # other systems can wake one (default: off)
  keep_days: 90
features: {standing: false}  # switches all of it off
```

`keystone check` finds a trigger or `notify` that can't be imported, an agent that isn't there, and an agent that proposes what could never run. Runs of standing agents use the background class of the model queue, so people who are waiting go first.

## Over HTTP

| Route | |
|---|---|
| `GET /standing` | the caller's own. `can` lists what they may do with each now |
| `POST /standing` | `{"name", "goal", "trigger": {"kind": …}, "entry", "tell", "drafts", "asks", "repeat", "needs", "if_missing", "keep", "channel", "depth"}`. It works from then on |
| `GET`, `PATCH`, `DELETE /standing/{id}` | deleting stops a run it works on; its chat stays |
| `POST /standing/{id}/confirm`, `/pause`, `/resume`, `/run` | `/run`: now, whatever its trigger says. The run is told what it waits for otherwise |
| `POST /standing/{id}/try` | one run that changes nothing and lists what it would have done |
| `POST /standing/{id}/seen` | the person looked at what it told |
| `GET`, `POST /standing/{id}/hook` | the address and secret of its webhook; `POST` renews the secret |
| `POST`, `DELETE /standing/news/{id}/fewer` | fewer like this |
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

Two more things a trigger may say:

- `catches_up = True`: after "resume all" it goes on from what it last saw, and so tells what happened during the pause.
- `for_line(cls, figure, *, unit, above, below, every)`, a class method: somebody asks in a chat to be told "when it goes above 2,500". Return a trigger of yours where it suits this figure better than a look now and then, else `None`.

An agent that may not work by itself (`standing.agents`) can still propose a job in a chat, for one that may.

`display` holds the project's formats and words, for `words` and for `look.display` in `check`. Its settings come from the person who sets it up, so check them as you would any input. `look.read(recipe)` reads a held figure again as that person.

**Where they are kept:** `Standing(ks, store=…)` takes any `StandingStore`. **Who may, and as whom:** `rules=Rules(person=…, may=…)`. **How a run is worked on:** `Clock(standing, runner)` takes any `Runner`.

A question whose answer should come with everything else in the morning, and not in a chat of its own, is a section of the [brief](brief.md).
