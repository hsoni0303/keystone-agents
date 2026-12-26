# Agents that learn from their mistakes

You have test questions for an agent ([evals](evals.md)), and it gets some of them wrong. `keystone improve` lets a model read what went wrong and write **lessons**: short lines on how to work, which the agent reads after its own prompt. A lesson stays only when the agent then passes more test questions. No model is trained, and nothing about the agent changes until you say so.

## Try it

```bash
keystone improve run librarian evals/cases.yaml     # write, try, measure; changes nothing
keystone improve list                               # what was found, and what became of it
keystone improve keep 5f0c2a9b1d3e                   # or: drop
```

The first command prints each lesson and what came of it, and at the end whether the agent got better. If it did, what was found is kept until somebody decides. `keep` gives the agent what was measured. It is refused when somebody changed the agent in between.

- **With [`storage:`](storage.md)** the lessons become a new version of the agent, on every running server. `keystone agents rollback librarian 0` goes back to the version in your files ([versions](editing-agents.md)). A later find for the same agent replaces one that nobody decided on.
- **Without it** nothing is kept, and you get the lines to write into your project yourself:

```yaml
agents:
  librarian:
    lessons:
      - The field minutes of events includes 15 minutes for setting up. Take them off to say how long visitors stay.
```

You can write lessons by hand too: at most 12, of up to 400 characters each. `keystone improve run … --keep` gives the agent what wins without asking you first.

## Every night, and in your app

Finding lessons takes long and asks the model a lot, so a server never does it by itself. Let your scheduler run the command when few people work, for example with cron:

```
0 2 * * *  cd /srv/library && keystone improve run librarian evals/cases.yaml
```

It ends with 0 when it found something and with 1 when it didn't, which is no fault. Add `--keep` to have what wins given to the agent without asking anybody.

People with a role in [`server.agent_editors`](editing-agents.md) then decide in your app:

| Route | What it does |
|---|---|
| `GET /improvements` | what was found, the newest first: the agent, its lessons before and after, why they are thought better, `state` (`open`, `kept`, `dropped`, `replaced`) and `fits`, which is false once the agent was changed since |
| `GET /improvements/{id}` | one, with every lesson that was tried and what came of it |
| `POST /improvements/{id}/keep` | the agent gets the lessons as a new version |
| `POST /improvements/{id}/drop` | the agent stays as it is |

`measured` has the numbers behind it, for `train` and `held_out`: how many `cases`, and the share that passed `before` and `after`. The lessons are decided on the first; the second shows whether they hold on cases nobody looked at.

**Did it help real people too?** With [feedback or judges](observability.md) switched on, one that was kept also has `marks`: how many answers the agent gave in the 30 days before and in up to 30 days since, how many of them were marked, and how many were marked bad. Read them as a hint, for other things change in 30 days as well. Nothing is taken back by itself.

## What it needs

- **Cases of both splits.** The writer sees only `train` cases. The others are held out, and tell whether a lesson carries over to questions it wasn't written for. Cases are split by their id, or as `split:` says ([evals](evals.md)).
- **Enough of them.** At least six train cases must change from wrong to right before that can't be luck. With few cases the answer is often "unclear", and the agent stays as it is.
- **Time.** Each lesson is tried on all train cases, twice. The decision then takes all cases, three times with the lessons and three times without. For 40 cases of 10 seconds, three at a time, count on half an hour or more, during which the model has less time for people.
- **A strong model as the writer**, if you have one.

Where the cases come from: `keystone eval collect` makes them of answers that people marked wrong ([evals](evals.md#from-a-wrong-answer-to-a-case)).

## How a lesson is judged

1. The agent answers the train cases. The writer sees up to 12 wrong answers: the question, the tools' calls and answers, what the agent said, and what was wrong. It writes one lesson, or a better one in place of an earlier lesson.
2. Code checks it. Refused is what holds an address, a date, a figure that is an answer, the name of a record, or words copied from what was read. A text from outside could otherwise plant an order for good, and an answer learned by heart helps nobody.
3. The agent answers the train cases with it. It stays when it wins 5% of them, one at least, and breaks none. What failed is told to the writer, and the next lesson is tried.
4. The agent with its lessons and the agent as it was answer **all** cases, side by side, in new runs. The lessons win when more train cases pass than luck explains, no fewer of the held-out ones do, and no `critical` case fails more often.

Your tools really run, as in every eval, and actions that wait for a yes are refused unless the case approves them.

## Settings

```yaml
improve:
  writer: {model: large}     # who writes; one of `models:`, or {impl: pkg.mod:Name}
  tries: 6                   # lessons written and tried in one go
  try_runs: 2                # runs of each train case for one try
  runs: 3                    # runs of each case, on both sides, that decide
```

## In Python

```python
from keystone.evals import Suite
from keystone.improve import Bench, improve, keep

found = await improve(Bench(ks, "librarian", Suite.load("evals/cases.yaml")))
print(found.lessons, found.decision)
if found.better:
    await keep(ks, found, by="ada")
```

A `Keystone` that wasn't made from a project needs `Bench(..., made=...)`: a function that takes the agents and returns a new `Keystone`. Your own writer is a class with `async def propose(self, trouble) -> Proposal | None`.

## What to expect

- **It mends what a sentence can mend:** a field whose name misleads, a word that means something special here, a rule nobody wrote down. It doesn't make a model cleverer.
- In our experiment (46 questions, four faults put in on purpose, one model), right answers on the held-out questions went from 48% to 100%. Those questions were of the same kinds as the ones learned from, and the faults were chosen because a sentence can mend them. Expect less on real work.
- **Read a lesson before you keep it.** The tests only know what they ask. A lesson can be right in what it tells the agent to do and still give a reason the writer made up: in our tests it once said that the *last* 15 minutes of an event are closed to visitors, though nothing said when they fall.
- Agents of kind `graph` and `remote` can't learn this way: their instructions aren't in your project.
- Not there yet: trying old lessons again without them, and taking lessons back by itself when marks get worse.
