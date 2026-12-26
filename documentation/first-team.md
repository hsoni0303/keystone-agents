# Your first team

A team splits the work among agents that each know their own part, instead of giving one agent every tool.

It is an **orchestrator** with **members**. The orchestrator works out what a question needs, asks its members for it (what, never how), and writes the answer from their reports. Members are workers with their own tools, or teams of their own.

**Do you need one?** Begin with one agent and its tools. Make a team when
- the parts have words, rules or data of their own that get in each other's way in one prompt;
- one agent would have so many tools that it picks the wrong one;
- a question falls into parts that can be looked into at the same time;
- some data may be seen by one part only.

Otherwise one agent is quicker and cheaper: every member reads and writes tokens of its own. We asked two of the examples the same questions three times each, as a team of three and as one agent with all the tools:

| | right: one agent | right: team | the one agent's time | its tokens |
|---|---|---|---|---|
| `examples/theatre`, 6 questions | 100% | 100% | 29% of the team's | 32% |
| `examples/library`, 14 questions | 95% | 93% | 32% of the team's | 53% |

The 2 points between them are chance. Neither example has the many tools or the long material a team is made for, so this says when *not* to make one. Try both on your questions with [`keystone eval`](evals.md).

This page follows `examples/shop`: a lead over a small shop's sales and customer service.

```yaml
version: 1
default_model: local

models:
  local: {model: Qwen/Qwen3-32B, base_url: http://localhost:8000/v1, api_key: none}

packs: [../../packs/shop]        # what the shop's words and fields mean
entry: [shop_lead]               # whom people talk to

tools:                           # your own functions, by name
  sales_by_store: {import: "shop_tools.data:sales_by_store", kind: rows}
  support_tickets: {import: "shop_tools.data:support_tickets", kind: rows}

agents:
  shop_lead:
    kind: orchestrator
    description: Answers questions about the shop's sales and customer service.
    members: [sales, service]
    prompt: Answer first, in two to five sentences, then a table where stores, products or weeks are compared.
    answer: {parts: [tables]}    # a short answer: no sections or lists of figures

  sales:
    kind: worker
    description: Revenue and orders by store and week.
    tools: [sales_by_store, calculate, query]
    definitions: [Sales]         # headings of the pack's definitions.md

  service:
    kind: worker
    description: Support tickets by category, with first response time and satisfaction.
    tools: [support_tickets, calculate, query]
    definitions: [Service]
```

- **`description`** is how the lead chooses: say what the member covers, not how it works.
- **`prompt`** adds an agent's own instructions, as text or a file. keystone's come first, then the pack's, then these. `base_prompt` replaces keystone's.
- **`planning`** is `auto`: the lead plans when a question needs several steps.

```bash
keystone check -p examples/shop
keystone ask -p examples/shop "Which store had the most revenue this week, and what did customers complain about?"
```

## The same in Python

```python
from keystone.agents import Keystone
from keystone.core.specs import Orchestrator, Worker

sales = Worker(name="sales", description="Revenue and orders by store and week.",
               tools=[sales_by_store, "calculate", "query"])        # a function, or a name
service = Worker(name="service", description="Support tickets by category.",
                 tools=[support_tickets, "calculate", "query"])
lead = Orchestrator(name="shop_lead", description="Answers questions about the shop.", members=[sales, service])

ks = Keystone([lead], models=my_model, pack="packs/shop")
```

`models` takes a LangChain chat model, or settings by name as in YAML.

## Reports, answers and checks

- A worker ends with a report: findings, what is uncertain, what isn't its own to answer.
- The orchestrator ends with an answer.
- In both, a figure is a reference to a held result, `{sales1.p1.total}`, and code writes the number. Code then checks that references exist, no figure was typed, stated comparisons hold, parts add up to their wholes, and a weekday written beside a date is that day's own. What fails goes back once with every problem named; the model corrects those places only.
- **Rules with a number belong in the agent's `prompt`:** "VAT is 19%", "take off 15 minutes for setting up". The agent may work with the numbers that stand there and name them. So don't write made-up figures there as examples: they would count as given too.
- **"I've started it" has to be true** (the check `done`): an answer that says so goes back when no tool did it, for agents with a tool that [starts, arranges, remembers or changes](assistant.md#ive-started-it-has-to-be-true) something.
- `answer.checks` and `report.checks` choose the checks, `answer.attempts` how often a draft goes back (2). After that it goes out with what is wrong written under it, or, with `answer.refused: leave_out`, without those sentences, and says how many are missing. `answer: text` ends in plain text instead.
- **Sentences about a whole list are counted by code** (the check `counts`): in "Harbour and Hill are the only two down more than 10%" every figure can be right and the sentence wrong. "The only two", "none", "all", "7 of the 20", "most" and "the rest" are counted over every row, and a wrong one goes back with the right number and the names. A sentence that code can't read whole, such as one about "all branches in the north", is left alone, and so is a list that was cut. It reads English only.
- The writer doesn't see a figure's value. So code leaves the minus out after "down" or "fell by", writes a unit, a name or a day once where the writer has said it already, and sends "rose" beside a figure below zero back.
- **A check of your own** is a function that returns what is wrong. Name its module under `plugins` and the check under `answer.checks`:

  ```python
  from keystone.verify.protocols import CheckContext, Issue, check

  @check("promises")
  def no_promises(obj, ctx: CheckContext) -> list[Issue]:
      text = getattr(obj, "summary", "")
      return [Issue("promises", "summary", "promise no delivery day: say when it was sent")] if "will arrive" in text else []
  ```

  `ctx.asked` is the question, `ctx.alone` says that nobody is there (a job of a standing agent), `ctx.done` names the tools that did their work for this question.
- `answer.parts` says what an answer may hold besides its summary, for short answers: `answer: {parts: [tables]}`, or `[]` for the summary alone. A table stands beside the chat unless the agent marks it as the answer itself ([how a client sees it](server-and-ui.md)). Caveats and what was not covered always stay.

## While it works

- An agent that needs the person asks; the run waits and `resume` continues it.
- `ks.steer(thread_id, "only online orders")` reaches the agents still working.
- `ks.answer_now(thread_id)` stops the work: the answer is written from what is there. A model that is still only thinking is given up and asked for a few sentences at once; a reply that says something already is kept.

Members work alone and report to the lead. If they should be asked again, tell each other what they find, or show their work on a board: [Members that work together](working-together.md).

Next: [Several leads, and teams inside teams](multiple-leads-and-nesting.md).
