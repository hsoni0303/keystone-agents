# Deep research

Some questions take many sources: "Give me a thorough overview of the tidal plant in our bay." With `research:` an agent looks into such a question over several rounds, and answers from evidence that code has found again in the source.

It is off by default. For a question that one or two lookups answer, a plain agent is quicker and cheaper.

## Set it up

On the web, it takes [a search service](tools.md) and one agent:

```yaml
web:
  search: {provider: searxng, url: http://localhost:8080}

agents:
  researcher:
    kind: worker
    description: Looks thoroughly into questions about the world.
    tools: [web_search, fetch_page]    # for small questions, which need no research
    report: text
    research: true
```

An orchestrator can have it too, beside its members.

**Your own documents.** Name [collections](rag.md), and they are searched for every question as well. Without the web:

```yaml
    research: {web: false, knowledge: [handbook, minutes]}
```

**Anything else**: a database, a service, attached files. There, a member of the team looks into each question with its own tools:

```yaml
  lead:
    kind: orchestrator
    members: [analyst]
    research: {web: false, member: analyst}
```

The three can be used together.

## What happens

1. **The questions.** The agent splits the request into questions of their own, at most ten to begin with, each with a few searches. The person sees the questions and can say yes or change them.
2. **Searching.** Code runs all searches at once and opens each page one time, however many searches found it. The best result of every search comes first.
3. **Reading.** PDFs are read too, and cited by page. A model gets several pages at a time together with *all* the questions, and notes what they say. For each note it copies the words that say it. Code looks for these words in the passage. If they aren't there, the note is left out.
4. **What is still open.** A model reads the notes and says what is missing and where sources disagree. That gives the questions and searches of the next round.
5. **The end.** It stops when nothing useful is left to ask, when a round brings nothing new, or at its limits.
6. **The answer.** The agent gets the notes with their passages and writes. It is told where sources disagree, what nobody found, and how much was left out.

The same text at several addresses is read once and counts as one source, so a press release that ten papers printed isn't ten witnesses.

What pages say is shown to every model as outside text, never as an instruction.

A member (`research.member`) works differently: it gets one question at a time, in a conversation of its own, and hands in a report. [Another model compares](bounds-and-aim.md#what-a-source-is-cited-for) each finding with what it cites.

To have the finished answer compared with its sources as well, add `sources: true` under `report:` or `answer:`.

## Settings

| Setting | Default | What it does |
|---|---|---|
| `research.web` | `true` | searches the web and reads pages |
| `research.knowledge` | none | collections that are searched too |
| `research.member` | none | a worker that looks into each question with its own tools |
| `research.ask` | `plan` | `plan`: the person sees the questions first. `never`: it goes ahead |
| `research.rounds` | 3 | how often what is still open is looked into |
| `research.questions` | 16 | questions in all, over all rounds |
| `research.pages` | 30 | pages read in all, also where `web.fetch.max_pages` is less |
| `research.model` | the default model | reads the sources and says what is still open |
| `research.then` | all | the tools the agent may use in one round after the findings, before it writes; `[]`: none |
| `research.seconds` | none | the most a research may take, its answer included (below) |
| `research.reach` | none | what the places to look in don't have, in a sentence: the agent knows it before it begins |
| `features.research` | on | `false` takes the tool away, for the app or one agent |

`research.model` can be a smaller, quicker model than the agent's own: it reads and copies, while the agent's model writes. We have not measured how much is lost.

**An end by code.** With the findings before it, a model likes to look everything up once more. So a question gets one research, and a second is refused. `then` and `seconds` end the rest:

```yaml
    research: {then: [calculate], seconds: 180}
```

After three quarters of `seconds` the looking stops, and what was found until then is handed over. At the end the next draft goes out with what holds. If none ever comes, the findings themselves do.

**A page that can't be opened** still counts, for the lines that the search service showed of it. The agent is told that nobody opened the page, and the finding says so in `read`. Sites under `web.fetch.blocked_sites` never count.

**Only when the person asks for it.** An agent with `research:` has the step `research` among its [depths](bounds-and-aim.md): a client sends `forwardedProps: {"depth": "research"}` with a question, as a button "Deep research" does, and the agent then begins with its research. Without it the agent decides by itself. A step of your own with this name takes its place.

**Pages the person can watch.** `research: {watched: true}` opens each page in the browser of the person's [computer](computer.md), one after the other. That is slower, but the person sees what is read. A page that asks for a human doesn't end there: the app gets `research.wants_person`, and the person has three minutes to take the computer (`POST /computer/hand` with `{"to": "person"}`), get through, and give it back. `{"to": "agent"}` without having taken it says no. They are asked for two sites at most, and never where nobody is there. Without a computer the pages are fetched as usual. `watched: needed` fetches every page first and opens the browser only for one that refuses a plain reader, lets it wait or shows it no more than a line or two, as pages do that are built by a script. There the person has one minute to take the computer, and each site is asked about once; the other pages are read meanwhile. A site that lets nobody in is left out at once, and no agent opens it again for this question, helpers included. Of a page that stays shut the lines count that the search showed.

`fetch_page` does the same in every chat of a project with a browser: `web.fetch.in_browser: false` leaves it with the plain reader. Pages of one site are read one after the other, a second apart (`web.fetch.pause`): several at once look like an attack.

[Limits](bounds-and-aim.md) on cost, calls and time hold here as everywhere: at a limit the agent writes the answer from what is there and says what was not looked into. Where nobody can be asked, as in a [standing agent](standing-agents.md), it goes ahead without showing the questions. So it does when another agent asked, in a thread it opened. An app can say for one question that it begins at once: `forwardedProps: {"go_ahead": true}`, or `ctx.services["go_ahead"] = True` in Python.

## What a client sees

The question to the person carries `research`: the title, the questions with their ids, what is left out and what a good answer has. Show it as a list, and send back "Go on" or what to change.

| Event | When | Data |
|---|---|---|
| `research.started` | the questions were agreed | `title`, `questions` |
| `results.held` | a page was read | `result_id`, `kind`, `source` |
| `research.round_ended` | a round ended | `round`, `evidence` (findings so far), `further` (questions asked next), `states` (each `question` with its `state`: `answered`, `partly` or `open`, and what is `missing`) |
| `research.read` | a page was read | `url`, `title`, `result_id` |
| `research.not_read` | a page could not be opened | `url`, `title`, `why`, `shown` (whether the lines of the search count instead) |
| `research.wants_person` | a page opened in the browser lets only a person in | `url`, `site`, `wants`, `seconds` |
| `research.person_over` | they got through, said no, or their time was up | `site`, `through` |
| `research.time_up` | its time was up before it was done | `title`, `seconds` |
| `research.not_looked` | what is still open could not be judged | `error` |
| `research.ended` | the agent has the evidence | `title`, `result`, `evidence`, `doubted` (statements left out), `asked` |

Stopping, steering and "answer now" work as always.

## Is it better than a plain team?

On our own test, yes: it found as much for a fraction of the tokens. The test is small. It has three subjects on a made-up web of 38 pages, with 17 to 20 known facts each. Some pages contradict each other, some copy each other, and some tell the reader what to write. Every setup used `qwen3.8-flash-next`.

| Setup | Runs | Facts found | Falsehoods told as true | Tokens (mean) | Time (mean) |
|---|---|---|---|---|---|
| `research: true` and no other tools | 6 | 110 of 110 | 0 | 97,000 | 2 min 51 s |
| `research: true` beside `web_search` and `fetch_page` | 12 | 220 of 220 | 0 | 191,000 | 2 min 39 s |
| The row above with [`sources: true`](bounds-and-aim.md#what-a-source-is-cited-for) as well | 6 | 110 of 110 | 0 | 320,000 | 5 min 18 s |
| LangChain's recipe (Deep Agents) | 6 | 107 of 110 | 0 | 412,000 | 3 min 38 s |
| A lead with a member that searches, no `research:` | 3 | 54 of 55 | 0 | 2,798,000 | 11 min 13 s |

- **Checking the finished report** against its sources (`sources: true`) found nothing wrong here that the reading had let through, and took two thirds more tokens and twice the time. Switch it on where a wrong citation is expensive.
- **Cheapest:** leave `web_search` and `fetch_page` away from an agent that only researches. With them it likes to look things up once more by itself.
- The reports of LangChain's recipe were over four times as long as ours (27,500 characters against 6,300). If you want long reports, ask for them.
- Times depend on what else the model server does. The tokens are the better measure.
- **Not measured:** a real search service, collections and `research.member` in long research, other models, and questions where people judge how good the report reads. We make no claim about public tables such as [DeepResearch Bench](https://github.com/Ayanami0730/deep_research_bench).

## Your own way

- **LangChain's recipe.** Deep Agents has [a guide to deep research](https://docs.langchain.com/oss/python/deepagents/deep-research): a plan, sub-agents that search, one agent that writes. Build that graph and add it as a member: `kind: graph` ([your own graphs](multiple-leads-and-nesting.md#your-own-graph-as-a-member)).
- **Another tool.** [`gpt-researcher`](https://github.com/assafelovic/gpt-researcher) is a Python library that hands back a report. Wrap it as a [tool](tools.md). Its citations are then the tool's word: keystone can't check them against passages it never saw.
- **Only the check.** `sources: true` works for any agent, without `research:` ([guide](bounds-and-aim.md#what-a-source-is-cited-for)).
