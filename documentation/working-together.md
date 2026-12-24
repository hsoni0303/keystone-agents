# Members that work together

A lead gives a member a task, and gets one report back. That is enough for most questions, and it is all a team does unless you ask for more. `together:` on the orchestrator adds three things, each on its own:

| Part | What it adds | What it costs |
|---|---|---|
| `ask_again` | the lead goes back to a member that still knows what it read | one more tool for the lead to read. When it is used, the member's earlier messages are sent to the model again |
| `notes` | members that work at the same time tell and ask each other | two more tools for every member, and a model call for each note |
| `board` | every piece of the team's work in view, for clients and for each member that begins; members may suggest a piece | one more tool for every member, and a line for each other piece |

```yaml
agents:
  museum_lead:
    kind: orchestrator
    description: Answers questions about the museum's visitors, objects and events.
    members: [visits, collection, programme]
    together: {ask_again: true}          # or `together: true` for all three
```

Everything is off by default. See [What we measured](#what-we-measured) before you switch a part on.

## Ask a member again

Each call to a member has a name, such as `visits1`. The lead can go on with it:

> `ask_again(call: "visits1", need: "And on the 7th of November?")`

- The member has its earlier messages and results. It reads only what is new.
- References of the first report stay valid. New results are numbered on: `{visits1.p1}`, then `{visits1.p2}`.
- **If the member still works**, it gets the text as a message before its next step.
- **If its call failed**, it goes on from what it had read. When it then reports, a plan step that had failed counts as done.
- **If it waits for a person's yes**, that comes first.

```yaml
together:
  ask_again:
    rounds: 3          # follow-ups one call may get in one question
    within: question   # `chat`: also in the chat's next questions
    keep: 8            # with `chat`: how many calls stay to be asked
```

With `within: chat`, a call leaves a short record for the chat's next question instead of all its messages. Figures that are too old, or were read again since, are not used from it: the member reads them anew.

A `graph` member gets its conversation so far. A `remote` member (A2A) gets a new task in the same conversation, which names the task before it; what it remembers is up to the agent there. Both only within one question.

## Notes between members

Members that run at the same time get two tools:

- `tell_member(to, text)`: a finding that matters to another member, or to `all`. It is read before that member's next step.
- `ask_member(to, question)`: one thing another member's task answers. It waits a while for the answer. If the other has already reported, the report is the answer.

What keeps this in hand:

- **A note is checked like a report.** A figure must be a reference to a held result, so a wrong number can't travel between members.
- **A note is information, never an order.** It doesn't carry the person's rights and can't stand in for their yes. If its writer has read pages or files from outside, the note is marked as from outside too.
- **Nobody waits in a circle.** If the member you ask is already waiting for you, directly or through others, the question is passed on and you go on without waiting.
- **A question without an answer isn't lost.** It stands beside the report of the member that asked, and the lead sees it.

```yaml
together:
  notes:
    most: 4            # notes and questions one call may send
    chars: 600         # the longest one
    wait_seconds: 60   # how long a question waits; 0: never
```

Graph and remote members neither write nor read notes.

## The board

The board is the lead's plan, with the calls it made beside the plan and the pieces that members suggest. Each piece says who has it, what it waits for and how it stands. You don't fill it in: it is read from what the team does.

- **Clients** get the whole board as a `board.changed` event whenever a piece moves.
- **A member that begins** reads one line for each other piece, so that it doesn't do another's work.
- **A member that finds something missing** calls `suggest_step(need, why, member?)`. The suggestion stands beside its report. Only the lead puts it to work: with `manage_work`, action `take`, or by delegating.

```yaml
together:
  board:
    suggestions: 2     # pieces one call may suggest
```

## In Python

```python
from keystone.core.specs import Orchestrator

lead = Orchestrator(name="museum_lead", description="Answers questions about the museum.",
                    members=[visits, collection], together={"ask_again": True})
```

## Showing it to people

| Event | When | Fields |
|---|---|---|
| `delegation.started`, `delegation.finished` | also for a follow-up | as before, and `round` from the second on (2, 3 …) |
| `note.sent` | a member told or asked another something | `to`, `asks`, `text` |
| `board.changed` | a piece moved | `pieces`: each with `id`, `member`, `need`, `status`, `call`, `waits_for`; a suggested one also `by` and `why` |

`GET /capabilities` has an entry `together`: on when an agent served there leads such a team. The switch `features: {together: false}` turns it off everywhere.

## What we measured

Twelve questions to a museum's team of three, two runs each, on one model (`qwen3.8-flash-next`), 2026-12-23. In five the answer goes back and forth between members, in five one piece needs what another finds, and in two the pieces have nothing to do with each other.

| | Right answers | Model calls | Tokens, average | Seconds, average (median) |
|---|---|---|---|---|
| nothing on | 24 of 24 | 21.5 | 172,000 | 124 (92) |
| `ask_again` | 23 of 24 | 21.3* | 162,000* | 123 (87) |
| `notes` | 24 of 24 | 23.8 | 193,000 | 121 (112) |
| `board` | 24 of 24 | 22.6 | 189,000 | 129 (102) |

\* without the one run that ran out of time (600 seconds), whose steps weren't kept. That question was the slowest with nothing on too (up to 424 seconds). Asked twice more with `ask_again`, it was answered in 230 and 84 seconds.

**No part gave better answers, and no difference in tokens or time is larger than chance.** The team without them was already right every time, so these questions can't show a gain in right answers. So leave all three off, unless you have a reason of your own.

Why so little changes: a plan already hands each step what earlier steps found, with the results behind it. A new call to a member starts from there. The lead used `ask_again` three times in 24 runs.

When a part may still be worth it:

- `ask_again`: people ask your lead for details of what it just reported, or a member's work is slow or costly to repeat.
- `notes`: members work at the same time and one often finds what another needs.
- `board`: you show people what the team is doing.

Try it on your own questions with [evals](evals.md): put `together:` under `variants:` and run `keystone eval ab`.

## When it doesn't work as you expect

- **The lead delegates again instead of asking again.** It may: a new call is right for new work. If follow-ups matter in your trade, say so in the lead's `prompt`: "For a detail about a report you have, ask that call again."
- **A member's question got no answer.** Look at the lead's result for `unanswered`. The other member may have reported before it read the question, or `wait_seconds` was too short.
- **After a crash** the lead's work goes on from where it was, but members that were at work begin again, and notes between them are gone.
