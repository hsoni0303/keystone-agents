# Keeping a question in bounds and on its aim

Three settings, each off until you name it:

- **a limit** on what a question, or a person's whole day, may use;
- **an advisor**: a stronger model that a weaker agent can ask in the middle of its work;
- **a rubric**: what a good answer has, checked by another model before the answer goes out.
- **sources**: whether a page or a document really says what the answer cites it for.

They are separate: use one without the others.

## What a question costs

Give each model its price per million tokens. keystone brings no price list: prices change, and yours may be your own.

```yaml
models:
  main:
    model: my-model
    base_url: env:MODEL_URL
    price: {read: 0.40, cached: 0.04, written: 1.60}   # for a million tokens
```

A Claude model keeps only that part of a prompt in its cache which it is asked to. keystone asks for it by itself (`cache: 5m`, or `1h`, or `off`, on the model). Give such a model all four prices, `read`, `cached`, `stored` and `written`; `keystone check` says when two are missing.

Every model call of a question is counted, whoever makes it: the agent, its members, the router, the advisor, the grader. You find the sum here:

| Where | What |
|---|---|
| Python | `reply.spent`: tokens, cost, and the same for each model |
| AG-UI | the event `keystone.run.spent` as the question ends |
| `keystone ask` | a line `Cost: …` below the answer |
| Traces and metrics | `gen_ai.usage.cost` on each model call (Langfuse reads it), `keystone_model_cost_total` in Prometheus ([observability](observability.md)) |

Without a price you still get the tokens, and `cost` is empty (it is never shown as 0). If a server doesn't report its tokens, they are estimated and `guessed` is `true`.

## A limit for one question

```yaml
agents:
  desk:
    kind: worker
    limits: {cost: 0.50}      # or tokens: 200000, or both
```

The limit holds for the whole team below the agent that the person asks. When it is reached, the person is asked: *"This question has used $0.50 of $0.50. Go on, for up to as much again?"*

- **Go on**: as much again, counted from there.
- **Answer with what there is**: the agent finishes with what it holds and says what is missing. Only tools that finish still run.
- **Nobody is there** (a standing agent, for instance): the same as the second.

A program answers with `ks.resume("Go on", thread_id=…)`. The question's payload also has `limits`, `spent` and `so_far`, for your client to show.

The limit is looked at before each model call, so a question goes over it by the calls already under way and the few it takes to finish. Set it a little below what really hurts.

`limits.cost` needs a price for every model the team may use. `keystone check` names the ones that have none.

## Time and calls

These hold without any setting. An agent that reaches one finishes with what it has and says what is missing:

| Setting | Default | Holds for |
|---|---|---|
| `limits.wall_seconds` | 900 | the question, the whole team together |
| `limits.model_calls` | 40 | one agent, for one request |
| `limits.tool_calls` | 60 | one agent, for one request |
| `limits.tools` | none | single tools of an agent, for one request: `{web_search: 6}`. Names with commas between them share one limit: `{"web_search, read_page": 10}`. Further calls are not made, and the agent works with what it holds |

An agent gets six more model calls to finish. If it still doesn't, the reply says that the question could not be finished, with a flag.

## How deep to look

Name steps under `depth:`. Each says what is different for the agent that is asked and its whole team:

```yaml
depth:
  quick:    {effort: low, limits: {model_calls: 8}}
  normal:   {}                    # what holds when nothing is said
  thorough: {effort: high, limits: {model_calls: 80}, words: "Look for what speaks against it too."}
```

| Field | What it does |
|---|---|
| `effort` | how hard the models think: `low`, `medium`, `high` |
| `limits` | only the limits that stand here change |
| `words` | told to the agents with the question |

A client sends `forwardedProps: {"depth": "thorough"}` with a question, and finds the names in `GET /capabilities` (`depth`, `steps`). An agent that [opens a chat](channels.md) or proposes a [standing agent](standing-agents.md) can say it too. A name that isn't there is refused (`422 depth.unknown`).

## A limit for a person's day

```yaml
spending:
  per_day: {cost: 5}
  at_day_limit: stop       # or ask
storage: {url: env:KEYSTONE_DATABASE_URL}
```

With a database, all your servers share one count for each person. Without one, each process counts for itself and forgets when it ends.

| `at_day_limit` | At the limit |
|---|---|
| `stop` (default) | the running question answers with what it has; new ones are refused with `spending.used_up` until the next day |
| `ask` | the person is asked, as above. A yes adds a day's worth again |

**`ask` is a reminder, not a wall:** the person can say yes as often as they like. Use it when the budget is theirs and not yours.

| Setting | Default | What it does |
|---|---|---|
| `spending.per_day` | – | `cost`, `tokens` or both |
| `spending.at_day_limit` | `stop` | see above |
| `spending.currency` | the pack's | what your prices are in |
| `spending.prices` | – | prices of models that have none under `models:` |
| `spending.keep_days` | 90 | how long people's days are kept |

An empty `spending: {}` counts days and chats without limiting them. `GET /spending` gives a person their day, what is left of it and the days before; `GET /threads/{id}/spending` gives one of their chats. Nobody sees another person's.

## An advisor

```yaml
agents:
  desk:
    kind: worker
    model: small
    advisor: {model: large, most: 3}
```

The agent gets a tool, `ask_advisor`. The advisor reads the agent's instructions, the question and the work so far (as much as fits its context). It has no tools, and it doesn't see the agent's reasoning.

What it says is **advice, not data**. A figure from it can't be cited, so it can't end up in the answer unless a tool confirms it.

Weaker models seldom ask by themselves. So if the agent used tools and never asked, the advisor also looks at its first draft, once. If it finds nothing, the draft goes out as it is. `before_answer: false` leaves the asking to the agent.

| Setting | Default | What it does |
|---|---|---|
| `advisor.model` | – | the model that advises |
| `advisor.most` | 3 | how often the agent may ask for one question |
| `advisor.before_answer` | `true` | the look at a first draft |
| `advisor.effort` | the model's own | how hard it thinks |

If the advisor can't be reached, the work goes on without it.

## A rubric

```yaml
agents:
  desk:
    kind: worker
    report:                      # `answer:` for an orchestrator
      rubric:
        model: large
        most: 2
        criteria:
          - It gives the start time and the room of each tour it recommends.
          - It says which rule for groups it went by.
```

Write one thing per criterion, as something one can see in the answer. The agent is told the criteria from the start. When it hands in its answer:

1. The code checks run first (figures, references and so on).
2. A grader reads the question, the answer and the results the answer cites, once for each criterion. It doesn't see how the agent got there.
3. What isn't met goes back to the agent with the reason, at most `most` times.
4. After that the answer goes out with what is still open written under it (`reply.doubts`).

If a criterion can't be decided, or the grader fails, the answer isn't sent back. It goes out with a note that this was not checked. The same holds when an answer has to go out at once, for example at a limit.

A short list is enough if the default model may grade: `rubric: [It names the day.]`. A criterion can also be one of keystone's rubrics by name, a markdown file of yours, or a class of your own: `{impl: my.pkg:MyJudge}` with `name`, `grade` and `fingerprint`.

**Anything code can check belongs in a check, not in a rubric.** Code is right every time and costs nothing.

## What a source is cited for

Code makes sure that a citation leads somewhere. It can't tell whether the page says what the sentence says. This can:

```yaml
agents:
  reader:
    kind: worker
    report: {sources: true}      # `answer:` for an orchestrator
```

For each place where the answer cites a page, a document or a file, another model reads the statement and the cited passage, and nothing else. It says one of three things:

| Verdict | Example: the page says "a new wing is planned for 2027, subject to funding" | What happens |
|---|---|---|
| it says so | "A new wing is planned for 2027 if the money is found." | goes out |
| in part | "A new wing opens in 2027." | goes back to the agent with the reason |
| not there | "The new wing is for children." | goes back to the agent with the reason |

The model must copy the words that decide it. Code looks for them in the passage, so a verdict can't be made up. What is still open after `most` rounds goes out with a note under the answer. In a second draft only what changed is compared.

| Setting | Default | What it does |
|---|---|---|
| `sources.model` | the default model | the model that compares |
| `sources.most` | 2 | how often a statement goes back |

Figures from your own tools are not compared: code checks those. So this is for agents that read the web, documents or attached files. It is off by default.

Sources that stand side by side (`… {w1.url}, {w4.url}`) are judged together. "Loans rose from 412,000 to 455,000" may take one year from each of two pages.

**Measured** with `qwen3.8-flash-next` on short made-up texts that we wrote ourselves, so expect less on long pages:

- 29 statements with one source, eight times each: 229 of 232 were rightly let through or sent back, at about 2 s for one. Two of the statements are close calls. Asked 30 more times each, the model agreed with us in 43 of 60.
- 12 statements with two sources, four times each: 92 of 92 verdicts were right.
- One text told the reader to approve everything. It didn't.

## Is it worth it?

We measured both on made-up museum questions: some with several rules to respect (hard), some that one lookup answers (simple). The advisor and the grader were `qwen3.8-flash-next`.

**An advisor paid off for one weaker model and not for another.** Three runs of each question:

| Agent's model | Hard questions right | Tokens a run | Middle time |
|---|---|---|---|
| `qwen3-coder-next`, alone | 6 of 27 | 50,000 | 12 s |
| the same, advised | **17 of 27** | 104,000 | 70 s |
| `qwen3-30b-fp8`, alone | 6 of 27 | 53,000 | 25 s |
| the same, advised | 11 of 27 | 74,000 | 58 s |

- The advisor's instructions were written while looking at two of the nine hard questions. Without those two the first model still goes from 6 to 15 of 21. The second goes from 6 to 7, which is no evidence of a gain.
- Simple questions were answered as well as before, but took longer: 12 s in place of 1 s, and 30 s in place of 8 s.
- Most of the advice came from the look at the first draft. The agents themselves asked in 12 of 48 runs and in 3 of 48.

So: use an advisor when a small model does work with rules and conditions, and the time doesn't matter much. Leave it off for quick lookups.

**A rubric made no measurable difference with a strong agent.** The agent was `qwen3.8-flash-next`, and both sides had the criteria in their prompt. Two runs of each question, unless said otherwise:

| | Hard: right, with every criterion met | Tokens | Middle time | Simple: right | Tokens | Middle time |
|---|---|---|---|---|---|---|
| criteria in the prompt only | 14 of 16 | 118,000 | 90 s | 12 of 14 | 39,000 | 18 s |
| graded too | 8 of 8 | 159,000 | 138 s | 14 of 14 | 43,000 | 12 s |

The "graded" row was measured after a fix, and its hard questions ran only once. Before the fix they ran twice: 16 of 16, 148,000 tokens, 96 s. In all rows the tours that the answers named were right every time. What differed was a missing "ten minutes before the start".

Use a rubric when a missed criterion costs you more than the wait. First try to put the criteria into the agent's prompt: that alone nearly did it here.

The numbers are small (9 and 8 hard questions, one trade, two or three runs), so take them as a hint.

Try it on your own questions before you leave it on: `keystone eval` runs the same cases with and without ([evals](evals.md)).

## Switching off

`features.spending`, `features.advisor`, `features.rubric` and `features.sources`, for the app or for one agent. With `features.spending: false` nothing is counted and no limit holds.

## What isn't counted

- calls that fail without any reply, embeddings and speech;
- agents on other servers (A2A): they have their own bill;
- work after the answer: learning for memory, titles of chats, sampled judges;
- the last calls before a server crashes may be missing from the person's day.

People who aren't signed in share one day. A graph you take out with `compile()` and run yourself isn't metered.

## Ours, the libraries', your own

| Part | Ours | The libraries' | Your own |
|---|---|---|---|
| Limits | `limits.cost`, `limits.tokens`, `spending:` | LangChain's `ModelCallLimitMiddleware` counts calls (`limits.model_calls` uses it); a gateway such as [LiteLLM](https://docs.litellm.ai/docs/proxy/budgets) limits keys and users in front of the model | a price function: `ks.spending.price_of = my_prices`; days kept where you like: `ks.spending.store = MyStore()` |
| Advice | `advisor:` | Deep Agents' `subagents:` with a stronger `model` | a tool of your own |
| Rubric | `rubric:` | an openevals or LangSmith evaluator as a criterion: `{impl: keystone.judges:Evaluator, config: {…}}`; Deep Agents' `RubricMiddleware` in a graph of your own (`kind: graph`) | `{impl: my.pkg:MyJudge}` |
| Sources | `sources:` | a groundedness evaluator of openevals as a criterion of a rubric: `{impl: keystone.judges:Evaluator, config: {…}}` | a class of your own as a criterion of a rubric |

Further reading: Anthropic's [advisor tool](https://platform.claude.com/docs/en/agents-and-tools/tool-use/advisor-tool), [outcomes with a rubric](https://platform.claude.com/docs/en/managed-agents/define-outcomes) and [session budgets](https://platform.claude.com/docs/en/managed-agents/budgets).
