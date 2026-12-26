# Packs

A **pack** is a folder that teaches keystone about one business domain: what its words mean, what its numbers
measure, how to show them, and what the agents should know before they answer. Agents and tools stay general; the
pack is where your domain lives.

You write a pack once and point any number of projects at it. It holds no code and no credentials: only YAML and
Markdown that a domain expert can read and change.

This folder holds one example, [`shop/`](shop/README.md): a small home-goods shop with sales, customer service and
returns. Read its README next to this page; every file described here has a working example there.

## Why packs exist

A language model doesn't know what *your* "revenue" means (before or after returns? with tax?), what unit a field is
in, or that your financial year starts in February. Without that, it guesses, and a guess in a business answer is a
wrong figure that looks right. A pack replaces the guesses with facts that keystone uses in four places:

| Where | What the pack changes |
|---|---|
| **The agents' instructions** | Each agent gets the definitions it needs and the list of terms with set meanings. |
| **The person's question** | Terms the question uses are looked up and their meanings put beside it. |
| **The data** | Each figure a tool returns gets its unit and meaning, so code can format and check it. |
| **The answer** | Figures are formatted by code (currency, decimals, dates), never typed by the model. |

## Using a pack

Name it in your project's `keystone.yaml`:

```yaml
packs: [../../packs/shop]     # a path, relative to keystone.yaml
```

Then check the project. Every problem in every file is reported at once, with the file, the line and a fix:

```bash
keystone check -p examples/shop
```

You can list several packs. Later packs override earlier ones: definitions, dictionary entries and prompts by name;
glossary terms are added together; kinds of request by name; `display`, `calendar`, `labels`, `data_rules` and `figures` are replaced whole by
the last pack that has the file.

## What goes in a pack

Only `pack.yaml` is required. Every other file is optional: leave one out and the features that need it are
switched off, and `keystone check` says which and why.

```
my_pack/
├── pack.yaml          required: the pack's name, version and entry agents
├── definitions.md     how your measures are defined, one ## section per topic
├── prompts/
│   ├── system.md      what every agent should know about the business
│   └── <agent>.md     instructions for one agent (when keystone.yaml gives it none)
├── skills/            instructions an agent opens only when it needs them
├── glossary.yaml      words with a set meaning here
├── dictionary.yaml    what each tool's fields mean, and their units
├── display.yaml       how figures and dates are shown
├── calendar.yaml      fiscal year and week start
├── labels.yaml        display names for agents and table columns
├── data_rules.yaml    master lists: codes and their names
├── requests.yaml      what agents may draft for a person to send, and who approves it
├── words.yaml         how your people's language says that something was done, or asks for longer work
└── figures.yaml       numbers that may be typed, and how close a checked total must be
```

The sections below explain each file: what it is for, its fields, and what keystone does with it.

---

### `pack.yaml` (required)

Names the pack.

```yaml
name: shop                     # required; how the pack is known
version: 0.1.0
keystone: ">=0.1"              # the keystone versions it works with
description: One sentence on the domain.
entry: [shop_lead]             # the agent(s) people talk to first
```

### `definitions.md`

How your measures are defined, in plain words, as Markdown. Each `## Heading` starts a section. Text before the
first `##` is ignored, so you can put a title or a note there.

An agent receives only the sections it asks for, by heading, in `keystone.yaml`:

```yaml
agents:
  sales:
    definitions: [Sales]      # gets the "## Sales" section only
```

Write what someone new to the business would get wrong: whether a measure is before or after tax, when returns
count, what "late" means. Keep each section short; it goes into the agent's instructions on every question.

### `prompts/`

Markdown files of instructions.
- `prompts/system.md` goes to **every** agent. Say what the business is and anything every answer must do
  (for example "say which stores and period a figure covers").
- `prompts/<agent name>.md` goes to that agent only, unless `keystone.yaml` gives the agent its own `prompt:`.

The whole file is sent to the model, so don't put notes for people in these files.

### `skills/`

Folders with a `SKILL.md` each: instructions an agent opens only when it needs them. An agent names the ones it may use
in its `skills:`.

### `glossary.yaml`

Words that have a set meaning in your business. When a question uses one (or one of its other names), its
meaning is put beside the question, and agents can look terms up with the `define` tool. Agents see the list of
term names in their instructions.

```yaml
terms:
  - term: revenue                          # required
    means: value of orders placed in the period, after discounts and before tax   # required
    also: [sales, takings, turnover]       # other words people use for it
    misread: profit (revenue is before costs)   # the common wrong reading, said to the model as a caution
    two_meanings: true                     # the model is told to say which reading it took
```

Add a term when people use a word loosely, when two teams mean different things by it, or when the obvious reading
is wrong.

### `dictionary.yaml`

The data dictionary: what each field a tool returns **means** and what **unit** it is in. This is what lets code
format "18420.0" as "$18,420", refuse to add dollars to counts, and tell the model what a figure is.

Entries are keyed by tool name, then by field path. A field inside a list is written `list.field`
(`rows.revenue` is the `revenue` of each row in `rows`).

```yaml
tools:
  sales_by_store:                             # the tool's name, as agents call it
    fields:
      rows.revenue: {meaning: revenue in the period, unit: "money:USD"}
      total_revenue: {meaning: revenue across all stores, unit: "money:USD"}
    reconciles:                               # see "Checking totals" below
      - {sum: rows.revenue, equals: total_revenue}
```

**Units** are written `kind` or `kind:detail`:

| Unit | For | Shown as |
|---|---|---|
| `money:USD` (any currency code) | amounts of money | $18,420 |
| `count` | whole things: orders, tickets, units | 491 |
| `percent` | percentages, held as 12.5 for 12.5% | 12.5% |
| `points` | the gap between two percents (82% − 71.5%); code gives it when it subtracts percents | 10.5 points |
| `ratio` | fractions, held as 0.25 for a quarter | 0.25 |
| `days` | durations in days | 6 days |
| `quantity:hours` (any word) | other measured amounts | 3.5 hours |
| `date`, `datetime` | dates and times | 21 Dec 2026 |
| `number`, `text` | anything else | as is |

An unknown unit is an error in `keystone check`, with the list of units to use.

`find_measure` tells an agent which tool carries a measure, and which colleague has that tool. It searches field names
and meanings, reads the person's words through the glossary, and forgives spelling mistakes; a good `meaning` makes
that work. `lists` says what one row of a list is and its key field, so "revenue by store" finds the list kept by
store, and "total revenue" the figure for the whole:

```yaml
    lists:
      rows: {row: one store, key: store}
```

**Checking totals.** `reconciles` says that a list's column adds up to a total: the `sum` of `rows.revenue` equals
`total_revenue`. The total can come from another tool (`equals: other_tool:total`), and `when: {period: period}`
limits the rule to results read with the same arguments. When an answer cites both and they differ, the `reconcile`
check sends the answer back and asks the agent to say, in its caveats,
which figure is right or that they differ.

The check runs on every answer and passes over a list that was cut. To turn it off for an agent, write its answer
checks in `keystone.yaml` without `reconcile`; the list replaces the default set.

**The period a figure covers.** Sales, loans or visits are added up over some days; a stock level is not. `period` says
where a tool's result gives those days, and code then states them under every answer that cites its figures:

```yaml
    period:
      - {from: window.start, to: window.end}                    # fields of the result, or arguments of the call
      - {fields: [rows.returns], over: the last 90 days}        # some figures only, in words
      - {over: "{period}"}                                      # what the field or argument `period` says
```

The first that names a field counts for it. When the data stops before the period does, the answer says up to which day
there is any; `data_from` names the field with the first day that has data, for a source that starts late. `when:
{basis: monthly}` limits an entry to calls with that argument.

**The same figure, counted another way.** `subject: [period]` says which arguments name the thing or the period the
figures are about. The other arguments say how it is counted. When a follow-up reads the same measure of the same
subject with another of those (members only, then members and guests), the answer is sent back once, to say that this
figure covers something else than the earlier one.

A field's `nulls` says what an empty value means; agents and the coding agent read it with the meaning.

### `display.yaml`

How code shows figures and dates in answers. Every field has a default, so write only what differs.

```yaml
locale: en
currency: {code: USD, symbol: "$"}
date_format: "%d %b %Y"             # Python strftime codes: 21 Dec 2026
timezone: UTC                       # times in answers are shown in this zone
```

Other fields: `datetime_format`, `time_format` and `month_format` (a month on a chart: Dec 2026), `decimal_sep`,
`thousands_sep`, `grouping` (`standard`, or `indian` for 12,34,567), `money_scale` (`auto` turns large amounts into
$4.27M), `significant`, `decimals` per unit kind, `null` (what a missing value shows as, `—` by default) and
`quantity_words` (`{kg: kilograms}`).

Numbers in questions, documents and pages are read the same way. Most say by themselves what parts their decimals:
`12,5`, `1.234,50` and `1,234.50` are read right everywhere. Only `1.234` and `1,234` can mean two things, and
`decimal_sep` decides. For German, write `decimal_sep: ","` and `thousands_sep: "."`; for French, `thousands_sep: " "`.

`locale` also gives months and days their names: `21. Dezember 2026` with `locale: de` and `date_format: "%d. %B %Y"`.
It needs the extra `languages` (`voice` has it too); without it, or to say them another way, put them under `words`.
Days that an agent types are read in English, and with that extra also in the project's language and ten others.

`words` says what keystone writes by itself (headings of an answer, notes under it, questions to a person) in your
language, by the English text:

```yaml
words:
  Next steps: Nächste Schritte
  "Data as of {}.": "Stand: {}."     # keep what stands in braces: it is filled in
```

`keystone words -p .` lists every phrase, with what your project says already. What you leave out stays English. This
changes no instruction to a model: an agent answers in the language it is asked in, or the one its prompt names.

### `calendar.yaml`

Your fiscal calendar, used by the `period` tool when a question says "last quarter" or "this financial year".

```yaml
fiscal_year_start_month: 2      # February; 1 (January) is a calendar year
week_start: monday              # the day a week begins: sunday, saturday, ...
weekend: [saturday, sunday]     # the days that are no working days
timezone: UTC                   # whose day "today" is
```

`fiscal_year_named_by: end` (the default) means that April 2025 to March 2026 is FY2026; write `start` if you call it
FY2025. "FY2025-26" is read the same way either way.

A period that is still running stops today: "this month" on 10 March is 1 to 10 March. Compared with the one before, it
is set against the same days of February, not against the whole month.

### `labels.yaml`

Names people see instead of internal ones.

```yaml
agents:
  shop_lead: Shop assistant     # used: the server lists the agent under this name
columns:                        # headings and names of codes in the tables of an answer
  store:
    label: Store                # shown for the column `store`
    values: {N01: North, S01: South}
```

### `data_rules.yaml`

**Master lists**: the codes your data uses and their names. The `resolve` tool matches what a person typed
("the north shop") to its code, and the `labels` tool turns codes into names. One exact match gives the code. When
several fit, or only close ones, `resolve` never picks: it returns the candidates so the agent can ask or say which it
took.

```yaml
masters:
  store:            # the list's name, as agents pass it to resolve and labels
    N01: North      # code: name
    S01: South
columns:
  store: {names: store}   # its codes come from the master list `store`: tables then show the name beside each code
  closed_at:        # a column's name, in the data of any tool
    type: date      # text, number, date or code (text that looks like a number: never added up)
    null_means: the ticket is still open
    sentinel_dates: ["1900-01-01"]    # placeholder dates: read as empty
```

### `figures.yaml`

Rules for the figure checks. keystone sends back an answer in which the model typed a number itself instead of
citing one from the data, because a typed number can't be traced to a source. This file tunes that check.

```yaml
constants: ["24/7", "365"]      # text that may be typed as is (masked before numbers are looked for)
spelled_also: ["dozen", "score"]  # extra number words that count as typed figures, like "twelve" already does
tolerance_relative: 0.005       # totals that should be equal may be 0.5% apart...
tolerance_absolute: 0.5         # ...or 0.5
```

Without a tolerance, two figures are equal when they agree to the last place the source gives: 180.4 stands for 180.3913,
and 306 for 306.4. Allow more only where the source rounds each row before it adds them up.

Words that state a multiple ("half", "two thirds of", "three times the", "doubled") are checked against the figures
beside them: "half of that total is {c1.value}" passes when that figure was calculated as the half, or when the total is
cited in the same sentence. "Half" means within 1%, "about half" 40 to 60%, "about" before any other within 10%.
English words only.

Years (1900–2100), dates, list numbering and numbers inside quoted names are never treated as typed figures, with
or without this file.

### `words.yaml`

keystone reads two things out of sentences, and has the English for them: that an answer says something was done
("I've started it"), and that a question asks for longer work ("analyse …"). Add your languages as regular
expressions; case makes no difference, and all languages hold at once.

```yaml
de:
  does:                         # by what a tool does: starts, arranges, remembers, changes, or a word of your own
    starts: ["\\bich habe\\b.*\\bgestartet\\b"]
  longer: ["^analysiere\\b", "\\bausführlich\\b"]
  at_once: ["\\bkurz\\b"]         # takes `longer` back
```

What they are for: [One assistant that hands work on](../documentation/assistant.md).

### `requests.yaml`

Requests that one person sends and another approves: a purchase, a discount, time off. An agent with the tool
`draft_request` drafts them from the data it holds; it can't send or approve one. How that works for people is in
the guide, "Requests somebody else approves".

```yaml
kinds:
  purchase:
    label: Purchase of titles
    about: asking for copies to be bought     # tells the agent when to draft one
    fields:                                   # said once for the whole request
      branch: {label: For branch, names: branches, required: false}
    lines:                                    # said on every line of its list; leave out for a request without a list
      title: {label: Title}
      copies: {label: Copies to buy, type: number, unit: count, above: 0, at_most: 20, total: true}
    approvers: {roles: [head_librarian]}      # and/or people: [user ids]; any one of them, never the one who asks
    record: {label: Order number}             # what is written down once it was carried out
```

Every request also has a title and a reason. What a field may say:

| Field | Meaning |
|---|---|
| `type` | `text` (the default), `number` or `date` |
| `required` | `false` if it may be left out |
| `unit` | the unit it is in, such as `count` or `money:EUR`; data in another kind of unit is refused |
| `names` | the master list in `data_rules.yaml` it is a code of; a name is read as its code |
| `choices` | the only values it may have |
| `above`, `at_most` | limits of a number |
| `total` | `true` on a line's number: the request shows its sum |

A kind may also have `max_lines` (500 unless set) and `whole: true`, for a list that can only be approved as a whole:
no line can be left out, and a list its source cut is refused.

`remind_after_days` is its own number of days until who can decide is reminded, where the project has
`notices.remind`; 0: never.

**`outcome` says how to find out whether it worked.** Code reads one figure when the request is sent and again when it
is carried out, and a last time so many days later. The request then says better, same or worse, with the figures.

```yaml
    outcome:
      tool: waiting_list            # a data tool of one of your agents, called as the person who asked
      args: {branch: "{branch}"}    # its arguments; "{branch}" is that field of the line or the request
      rows: rows                    # where the list is in what it gives
      match: {title: title}         # the row: the tool's column, and the field that has its value
      figure: waiting               # the column to compare
      label: Readers waiting
      better: lower                 # or higher
      after_days: 30                # after it was carried out
      moved_by: 0.05                # it must have moved by 5% to count (default: any change counts)
      absent: 0                     # the figure when the row is gone from a whole list (default: it can't be told)
```

Without `rows` and `match` there is one figure for the whole request, and `figure` says where it is in what the tool
gives (`count.all`). `keystone check` says when no agent has the tool, or when it does more than read.

Any other `.yaml` file in a pack is reported by `keystone check`, so a misspelled name is not silently ignored.

---

## Writing your own pack

1. **Start with `pack.yaml`** and one tool's entry in `dictionary.yaml`: units are what make figures right.
2. **Run `keystone check`** after each change; it reports every problem with its line and a fix.
3. **Add `definitions.md`** for each area an agent works in, and name the sections in the agents' `definitions:`.
4. **Add glossary terms** as you see questions use words loosely. A term per real misunderstanding beats a long list.
5. **Ask real questions** with `keystone dev -p <project>` (it reloads your edits between questions) and look at
   what the answers got wrong: most fixes are a sentence in a definition or a meaning in the dictionary.

## What a pack is not

- **Not code.** Tools are Python functions or MCP servers named in `keystone.yaml`; the pack only describes what
  they return.
- **Not secrets.** Model keys, tokens and connection details belong in `keystone.yaml` (read from the environment).
- **Not agents.** Agents are defined in `keystone.yaml`. A pack can name the entry agent and give agents prompts,
  but the team itself is the project's.
