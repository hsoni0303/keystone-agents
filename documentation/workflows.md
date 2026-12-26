# Swarm: the same work for each of many things

"Read every letter of this month and tell me how many complain about waiting." No tool can answer that: somebody has to read each letter. With `workflow:` your lead writes the work down once, and code gives each row of the list to a member.

```yaml
agents:
  office:
    kind: orchestrator
    members: [reader]
    tools: [list_letters, query]
    workflow: true
  reader:
    kind: worker
    description: Opens letters and says what is in them.
    tools: [open_letter]
```

It is off by default. It gives the lead one more tool, `run_phases`.

## What the lead writes

It fills in a form, never code:

```json
{"title": "Letters about waiting",
 "phases": [
   {"id": "read", "member": "reader", "each": "{p1.rows}",
    "need": "Open letter {item.letter} and say what it complains of.",
    "gives": [
      {"name": "about", "what": "what it complains of", "options": ["waiting", "food", "staff", "nothing"]},
      {"name": "minutes", "what": "how long they waited", "kind": "figure"}]},
   {"id": "check", "member": "reader", "each": "read",
    "where": [{"column": "about", "value": "waiting"}],
    "need": "Open letter {item.letter} again. Does it really complain about waiting?",
    "gives": [{"name": "right", "what": "whether it does", "kind": "yes_no"}]}]}
```

- **`each`** is the list to go through: one it holds, or an earlier phase. Leave it out, and the phase is one piece of work.
- **`items`** instead of `each`: things the person named themselves in the chat ("compare Bath, York and Leeds"). Code checks that the person did name each of them.
- **`where`** picks rows, as in `query`.
- **`need`** is the request. `{item.letter}` is filled in from the row.
- **`gives`** are the fields each piece hands back: a text, one word of a set (`options`), yes or no (`yes_no`), or a `figure`, with its `unit` where one is known (`min`), so that all rows have the same. A member hands in these fields and its caveats, and no report around them; where it has a `report.schema` of your own, that stays whole.

Each phase becomes one list (`ph1`, `ph2`), with the row, the fields, the member's call and how it went. The lead queries, ranks and cites it as any other list.

## What code takes care of

- **It checks everything first.** A wrong column, an unknown member or a missing list goes back to the lead with all mistakes at once. Nothing has run by then.
- **It counts first.** A later phase never has more pieces than the one it builds on, so the most it can take is known before it begins.
- **Figures keep their source.** A figure is a reference to what the member read, or a number that stands in a text it read. Code looks for it there, notes the source and converts it to the unit asked for (`9 kW` is 9,000 W). A number that stands nowhere goes back to the member. What was not said stays empty, and is not a zero. What the member hands in passes the same checks as always.
- **A piece that fails is a row that says why.** Later phases go on with those that were finished. A report that went out with remarks counts as failed here.
- **Finished work is kept.** If the lead asks for the same again, or the server restarts, only what is missing is done.
- **It stops when the question must stop:** at the person's "answer now", when time is up, and at your [limits](bounds-and-aim.md). What was finished is there to answer with.

## Settings

| Setting | Default | |
|---|---|---|
| `workflow.pieces` | 100 | pieces one question may take |
| `workflow.ask_above` | 20 | with more pieces than this, the person is asked first; `null`: never |

How many pieces run at once is the team's `max_parallel` (4), or the member's own.

Where nobody can be asked, as in a [standing agent](standing-agents.md), no more than `ask_above` pieces are run. Raise it for an agent that has to work through more.

## What a client sees

| Event | When | Data |
|---|---|---|
| `workflow.started` | the lead's phases passed the checks | `title`, `phases`: each with `id`, `member`, `each` |
| `workflow.phase_started` | a phase begins | `id`, `member`, `pieces`, `labels`: what each piece is about, in order |
| `workflow.piece_started` | a member begins with a piece | `phase`, `nr` (from 1), `label`, `call_id` |
| `workflow.piece_ended` | the piece ended | `phase`, `nr`, `status` (`done`, `failed`, `not_run`), `problem`, `call_id` |
| `workflow.phase_ended` | a phase ended | `id`, `result`, `pieces`, `done`, `failed`, `not_run` |
| `workflow.ended` | all is done, or it was stopped | `title`, `results` |

Each piece also sends `delegation.started` and `delegation.finished`, as every member's call. What was done stays with the chat: `GET /threads/{id}/workflows` lists each phase with its pieces.

`POST /threads/{id}/calls/{call_id}/stop` stops one piece, or one member that the lead asked with `delegate`. The others go on, and the lead is told that the person stopped it.

The question to the person carries `pieces`: how many each phase may take.

## What we measured

A lead with one reader got a month of made-up letters to a museum and three questions: how many complain about waiting, how many about the food, and the longest wait anybody complains of. Once with `workflow: true`, once with ordinary delegation, the same model (`qwen3.8-flash-next`), 2026-12-23.

| Letters | Way | All three right | Time | Model calls |
|---|---|---|---|---|
| 20 | delegation | 3 of 3 | 185 to 211 s | 31 to 36 |
| 20 | workflow | 3 of 3 | 205 to 586 s | 44 to 320 |
| 60 | delegation | 2 of 6 | 438 to 1,074 s | 78 to 152 |
| 60 | workflow | 5 of 6 | 554 to 1,025 s | 233 to 522 (last three runs) |

- **For a short list, don't use it.** Delegation was as right, quicker and cheaper.
- **For a long list it was right more often.** With delegation, two of the four wrong runs counted a letter too few or missed some, and two came to no answer. The wrong workflow run came to no answer.
- **It costs more calls**, since each letter gets a reader of its own. Time was about the same.
- Half of the 60-letter runs were made before a fault in the limits was mended that lost finished answers at the time limit (it hit one run of each way). Counting only the three after it: workflow 3 of 3, delegation 1 of 3.
- Six runs of one task are few. Take it as a direction, not as a rate.
- In two of the workflow answers one figure was not filled in and stood there as a remark ("not a figure"), beside the right figure further down.

## Limits

- **No piece can ask the person.** They run side by side. One that needs an approval fails and says so; the lead can give that part to the member with `delegate`.
- **Members elsewhere** (`remote`) and your own graphs can do a phase of one piece, but can't hand back fields.
- **There are no loops** ("until nothing new is found"). The lead looks at the list and writes the next phases.

## Your own way

Would you rather have the model write a program that calls agents? Deep Agents has that: its [interpreter](https://docs.langchain.com/oss/python/deepagents/dynamic-subagents) runs JavaScript that starts sub-agents. Add it under `middleware:`. We chose a form because code can check and count it before anything is spent, it needs no sandbox, and every figure keeps its source.
