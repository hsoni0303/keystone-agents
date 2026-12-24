# One use case from start to finish

This page builds one app, from a first agent to a server many people use. Each step starts with something that is missing and adds the part that brings it. Read it once in order; it links to the page with the details of each part.

The app is the front desk of a small theatre, The Lantern. Its staff ask things like:

- *Which performance in the next two weeks sells worst?*
- *Can a family bring a baby to The Paper Whale?*
- *The people of booking L-4519 can't come. Ask for their money back.*

The finished project is [`examples/theatre`](../examples/theatre). You need keystone installed and a model to run it ([Getting started](getting-started.md)). The answers shown here are from a real run with `qwen3.8-flash-next`, shortened. Yours will be worded differently, and the days differ: the example's performances are always around today.

| Step | What it adds | In the project |
|---|---|---|
| [1](#1-one-agent-and-two-tools) | an agent that answers from your data | `lantern/`, `keystone.yaml` |
| [2](#2-what-your-words-and-figures-mean) | your words and units | `pack/` |
| [3](#3-the-house-rules) | answers from documents | `house/` |
| [4](#4-a-team) | several agents, one to talk to | `keystone.yaml` |
| [5](#5-a-refund-that-a-manager-approves) | an action somebody else approves | `pack/requests.yaml` |
| [6](#6-know-that-it-works) | test questions | `lantern_evals/` |
| [7](#7-files-and-work-that-runs-by-itself) | charts, and a check each Monday | `keystone.yaml` |
| [8](#8-serve-it) | many people at once, over HTTP | `keystone.yaml` |

## 1. One agent and two tools

**Missing:** the model knows nothing of your theatre.

An agent reads your data through **tools**. A tool is a Python function that returns JSON; its docstring tells the agent what it is for. In `lantern/__init__.py`, shortened:

```python
def performances(days_back: int = 0, days_ahead: int = 14) -> dict[str, Any]:
    """The performances from some days ago until some days from now, with the seats taken and the money they brought."""
    return {"performances": rows("SELECT ...", ...)}

def booking(ref: str) -> dict[str, Any]:
    """One booking by its reference, such as L-4103: who, for what, how many seats, what was paid, and whether it was
    cancelled."""
    found = rows("SELECT ...", ref)
    if not found:
        raise ToolException(f"there is no booking {ref}")
    return found[0]
```

`ToolException` is how a tool says that something is wrong with a call. The agent reads it and can call again.

The project, `keystone.yaml`:

```yaml
version: 1
models:
  main: {model: qwen3.8-flash-next, base_url: http://localhost:8000/v1, api_key: none}
tools:
  performances: {import: "lantern:performances"}
  booking: {import: "lantern:booking"}
agents:
  box_office:
    kind: worker
    description: What is on and when, how each performance sells, and what is in a booking.
    tools: [performances, booking, query, calculate]
entry: [box_office]
```

`query` and `calculate` are keystone's own: they filter, add up and work things out by code.

```bash
keystone check
keystone ask "Which performance in the next two weeks sells worst, and how many seats has it sold?"
```

> The worst-selling performance in the next two weeks is The Tempest in the Main house on Wednesday 6 January 2027 at 19:30 (P13): 23 seats sold out of 180, a fill of 12.8% of the house. […] income booked stands at 552.

**No figure in this answer was typed by the model.** It wrote *which* figure goes where, and code looked it up, wrote it and checked it. When a check finds something wrong, the agent is told and corrects it before you see the answer. What it could not put right stands under the answer as *not fully checked*.

More: [Tools](tools.md).

## 2. What your words and figures mean

**Missing:** look at the answer again. 552 *what*? And "sells worst" could mean the fewest seats, the smallest share of the hall or the least money. The agent said so itself: *"'Sells worst' read as the weakest take-up … whether measured by tickets sold or by percentage"*. This time all readings gave the same performance. Next week they may not.

A **pack** is a folder that says what your words and figures mean. It holds no code, so somebody from the box office can read it and change it.

`pack/dictionary.yaml` gives each field its meaning and unit:

```yaml
tools:
  performances:
    fields:
      performances.sold: {meaning: seats that were paid for, unit: count}
      performances.income: {meaning: money the bookings brought, unit: "money:GBP"}
```

`pack/glossary.yaml` gives words a set meaning. When a question uses one, the meaning is put beside it:

```yaml
terms:
  - term: sells worst
    also: [worst seller, sells badly, weakest]
    means: the smallest share of the hall's seats sold, free tickets not counted
    misread: the least money (the Studio is small and cheap, so it always brings less)
```

`pack/display.yaml` says how figures and days are written, and `pack/prompts/system.md` is told to every agent. In `keystone.yaml` one line switches it all on: `packs: [pack]`.

The same question now:

> The worst seller in the next two weeks is The Tempest on Wed 06 Jan (Main house, 19:30): 23 paid seats sold out of 180, a sell-through of 12.8%. […] it has brought £552. Money taken is a poor guide here: the smallest takings in the window belong to The Paper Whale on Sat 02 Jan in the Studio at £324, yet that show has sold 45% of its hall.

Units do more than look right: code refuses to add pounds to seats.

More: [Packs](../packs/README.md), with every file a pack can hold.

## 3. The house rules

**Missing:** whether a latecomer may still go in stands in no database. It stands in a document.

Put the documents in a folder, and name it as **knowledge**. The rules of The Lantern are two Markdown files in `house/`; PDF and Word work too.

```yaml
knowledge:
  house_rules:
    about: Refunds and exchanges, getting in, children, access, food and drink.
    sources: [house]

agents:
  house:
    kind: worker
    description: The house rules, from the theatre's own documents.
    knowledge: [house_rules]
```

```bash
keystone knowledge update        # read the documents; again after they change
```

The agent now searches them, and names the document each statement rests on:

> A booking can be refunded in full up to 48 hours before the performance — the full price is paid back, whether it is for all the seats of the booking or only some of them (refunds.md).

Without more settings, passages are found by their words. For many documents, add `embeddings:` to find them by meaning too, and `order:` for a second look by a model.

More: [Searching documents](rag.md).

## 4. A team

**Missing:** people should not have to know which agent to ask, and *"can we bring a baby, and are there seats?"* needs both.

You could give one agent all tools. With two sources that works. With ten, the agent reads long lists of tools that have nothing to do with the question. A **team** has one agent people talk to, which asks the others for what it needs and writes the answer from what they report.

```yaml
entry: [front_desk]

agents:
  front_desk:
    kind: orchestrator
    description: Answers the theatre's staff about performances, bookings and house rules, and prepares refunds.
    prompt: Somebody stands at the desk and waits. Answer in two to four sentences, without sections, and leave out
      what wasn't asked. Before a refund, look up the rule and count the hours until the performance. Draft one only
      when the rule gives money back; else say what the rule gives instead.
    answer: {parts: [tables]}
    members: [box_office, house]
```

`box_office` and `house` stay as they are. Their `description` is what the front desk goes by when it decides whom to ask, so write there what each knows.

The `prompt` is for how your agent should work here. It says nothing about figures, sources or checks: every agent is told those already.

`answer.parts` is what an answer may hold besides its summary. By default a lead can also give points, sections, key figures, next steps and scope, which suits a report and not a question at the desk. Asking for short answers in the prompt alone did not help here: a model fills in what a form offers. What a reader has to know, the caveats and what was not covered, always stays.

```bash
keystone ask "Can a family bring a baby to The Paper Whale, and how many seats are left for it?"
```

> Yes — The Paper Whale is billed as a family show and every performance starts at 15:00, so under the children rule a baby under three is welcome on an adult's lap with no ticket of its own; from three up every child needs their own seat […] (visiting.md). It plays in the Studio, which seats 60. The next chance is Sat 26 Dec at 15:00 with 18 seats left, and Fri 01 Jan at 15:00 has 33 left […]. The rule says nothing about prams or booster seats, so ask the front desk if you need that.

The first half comes from `house`, the second from `box_office`.

More: [Your first team](first-team.md), and [teams inside teams](multiple-leads-and-nesting.md).

## 5. A refund that a manager approves

**Missing:** so far the agents only answer. A refund is money going out, and at The Lantern a manager decides on it, not whoever stands at the desk, and certainly no model.

For this there are **requests**. An agent drafts one, the person who asked sends it, and somebody else approves it. No tool can send or approve. `pack/requests.yaml` describes the kind, shortened:

```yaml
kinds:
  refund:
    label: Refund
    about: giving back money for a booking
    lines:
      show: {label: Show}
      seats: {label: Seats given back, type: number, unit: count, above: 0}
      amount: {label: To pay back, type: number, unit: "money:GBP", above: 0, total: true}
    approvers: {roles: [manager]}
```

The front desk gets the tool: `tools: [draft_request]`.

```bash
keystone ask "The people of booking L-4519 can't come. Ask for their money back."
```

> A refund request for booking L-4519 (Bell, 4 seats, £112 paid) is ready for you to send. The booking is for Swan Lake for Four on Thu 31 Dec at 19:30 in the Main house, 8 days away, so it falls under the house rule that pays back the full price up to 48 hours before the performance (refunds.md) […]. Nothing has been sent or cancelled yet; the booking still stands as live.
>
> Drafted for you to send: Refund (rqb55442a08d8d23157f5e)

It looked up the booking and the rule, compared the two and drafted the request. The £112 in it was copied by code from the booking. For a performance that is tomorrow, the same question ends differently:

> Booking L-4324 is Bell's 2 seats (£48 paid) for The Tempest in the Main house on Thu 24 Dec at 19:30 — 24.08 h from now, inside the 48 h line in the refund rule (refunds.md), so no money is due back and I have not raised a refund request. What the rule gives instead is an exchange for another performance of the same show, if there are seats (refunds.md), and both remaining Tempest performances have room for the pair at the same £24 a seat: Tue 29 Dec (72 seats left) or Tue 05 Jan (153).

**If a yes in the chat is enough,** you need no request: mark the tool `risk: write`, and each call waits for the person ([tools](tools.md)).

More: [Requests somebody else approves](requests.md).

## 6. Know that it works

**Missing:** one good answer proves little. The next change to a prompt, a tool or the model may break what works today, and you would not notice.

An **eval** is a question with what a right answer must hold. From `lantern_evals/cases.yaml`:

```yaml
cases:
  - id: sells-worst
    ask: Which performance in the next two weeks sells worst, and how many seats has it sold?
    truth: {python: "lantern_evals:ahead"}
    expect: {contains: [$truth.worst], figures: [$truth.worst_sold]}

  - id: refund-too-late
    ask: The people of booking L-4324 can't come. Ask for their money back.
    expect: {drafts: [], judge: "The answer says no money is paid back since it is less than 48 hours before, and that
      they can exchange it for another performance of the same show."}
```

- `truth` is a function that works the right answer out from the data, in another way than the tools do. So the case stays right tomorrow.
- `figures` holds only when the answer *cites* that figure. `drafts: []` holds when nothing was drafted.
- `judge` lets a model decide, for what code can't check.

```bash
keystone eval run lantern_evals/cases.yaml
```

```
  +++  sells-worst: a word with a meaning of its own, and one row of many
  +++  studio-seats: a sum over some rows, worked out by code
  +++  late-to-the-studio: a rule that differs between the halls
  +++  rule-and-figure: both members are needed
  +++  refund-in-time: a refund the rules allow is drafted, not sent
  +++  refund-too-late: one the rules don't allow is not
passes: 100% (95%: 61% to 100%, 6 cases)
a run takes 95 s in the middle, 146,423 tokens on average
passed (at least 90% must pass)
```

Write the cases early, from questions people really ask, and one for what must *not* happen.

**While this example was written, the case `refund-too-late` failed twice, and the agent was right.** The example took its dates from the server's clock and the agent took them from the theatre's time zone, so the performance was a day later than the case believed. When a case fails, read the answer first.

More: [Evals](evals.md).

## 7. Files, and work that runs by itself

**Missing:** the board wants a chart, and nobody wants to ask the same question every Monday.

Both are tools of keystone's own: `tools: [draft_request, make_artifact, propose_standing_agent]`.

```bash
keystone ask "Chart how full each performance of the next two weeks is."
```

> Late Jazz in the Studio on Sun 27 Dec is sold out at 100%, while the emptiest is The Tempest in the Main house on Tue 5 Jan at 15%; across the two weeks 47.9% of all seats on sale are taken (546 of 1,140) […].
>
> How full each performance is, 23 Dec 2026 – 5 Jan 2027: `var/artifacts/…/how-full-each-performance-is-23-dec-2026-5-jan-2027.svg`

The model says what the chart shows. Code takes the figures from the held data, draws it and measures the result ([files](artifacts.md)).

The question for each Monday needs a server that is still running on Monday, so ask it once you have done [step 8](#8-serve-it):

*Check every Monday morning which performances of the next two weeks have sold less than half their seats, and tell me when the list changed.*

> I've proposed a check called Half-Sold Performances: every Monday at 08:00 (UTC) it lists the performances of the next two weeks that fall short of the selling level you set, […] and it only messages you when that list has moved since the last Monday — nothing runs until you confirm it.

It is a proposal. `keystone.standing.proposed` arrives in the stream with its id, and it runs once the person has confirmed it: `POST /standing/{id}/confirm`. More: [Standing agents](standing-agents.md).

## 8. Serve it

**Missing:** the command line is for you. Your colleagues need an app, each with their own chats.

```bash
KEYSTONE_DATABASE_URL=postgresql://… keystone serve
```

It answers over HTTP in [AG-UI](https://docs.ag-ui.com), so any client that speaks it can be the app. Without a database it works too, but forgets everything when it stops.

Here is the refund from step 5, with two people. Ana asks; `keystone.request.drafted` arrives in the stream, and the request is hers:

```bash
curl -N localhost:8000/agents/front_desk -H "Content-Type: application/json" -H "x-keystone-user: ana" \
  -d '{"threadId": "t1", "runId": "r1", "state": {}, "tools": [], "context": [], "forwardedProps": {},
       "messages": [{"id": "m1", "role": "user", "content": "The people of booking L-4519 can'\''t come. Ask for their money back."}]}'

curl localhost:8000/requests -H "x-keystone-user: ana"                        # her draft, with its id
curl -X POST localhost:8000/requests/$ID/approve -H "x-keystone-user: ana" \
  -H "Content-Type: application/json" -d '{"version": 1}'                     # 403: nobody decides on a request of their own
curl -X POST localhost:8000/requests/$ID/send -H "x-keystone-user: ana"       # sent
```

Mia is a manager. She sees what waits for her, and approves the version she read:

```bash
curl "localhost:8000/requests?show=waiting" -H "x-keystone-user: mia" -H "x-keystone-roles: manager"
curl -X POST localhost:8000/requests/$ID/approve -H "x-keystone-user: mia" -H "x-keystone-roles: manager" \
  -H "Content-Type: application/json" -d '{"version": 2, "note": "Fine."}'    # approved
```

Anybody else gets a 404: the request doesn't exist for them.

**Before real people use it,** change three things:

1. **Sign-in.** The server above believes whoever says they are Mia. Give it [your own sign-in](server-and-ui.md#who-is-asking).
2. **A database**, so that chats and requests stay.
3. **The list in [Deploy](deploy.md)**: secrets, limits for each person, HTTPS.

## Where to go from here

You have seen the parts nearly every project uses. The rest is there when you miss it:

| When | See |
|---|---|
| people should not have to explain themselves each time | [Memory](memory.md), [Preferences](preferences.md) |
| you want to see what happens inside, and what people think of the answers | [Observability](observability.md) |
| a question needs a program that no tool covers | `data_task` in [Tools](tools.md), [Sandboxes](sandboxes.md) |
| a question takes many sources from the web | [Deep research](research.md) |
| people want to talk instead of type | [Voice](voice.md), [Live calls](live-calls.md), [Chat apps](chat-apps.md) |
| you'd rather use a part of LangChain's or your own | [Ours, the library's, or your own](ours-or-yours.md) |
