# Multiple leads and nesting

When one team isn't enough: teams inside teams, several agents that people can talk to, and members that keystone didn't make. All of it is one idea. An agent is a **worker** or an **orchestrator**, and an orchestrator's members can be anything that answers a request:
- workers;
- orchestrators (teams);
- your own LangGraph graphs (`kind: graph`);
- remote A2A agents (`kind: remote`).

## Teams inside teams

```yaml
agents:
  shop_lead:
    kind: orchestrator
    members: [sales, stock, research]

  research:
    kind: orchestrator
    description: Finds and reads outside sources and our manuals.
    members: [web_researcher, doc_reader]

  web_researcher:
    kind: worker
    tools: [web_search, fetch_page]

  doc_reader:
    kind: worker
    knowledge: [manuals]
    tools: [search_docs]
```

`shop_lead` delegates to `research` exactly as it delegates to `sales`. It doesn't know `research` is a team.

**Ids nest.** A call inside a member's team is named under its parent: `research1.web1`. A figure found there is `{research1.web1.p2.price}`. When `research` reports, it re-exports the figures its members found, so `shop_lead` cites them without knowing the depth.

**Depth is limited.** `max_depth` (default 4) stops runaway nesting. `keystone check` refuses cycles in the member graph.

## Several leads

An app can have several **entry agents**: agents people or other systems talk to directly.

```yaml
entry: [shop_lead, support_lead]

agents:
  support_lead:
    kind: orchestrator
    description: "Answers customer-support questions: orders, returns, manuals."
    members: [doc_reader, shop_lead]     # a whole lead used as a member
```

How the right lead answers:
- the client chooses: each entry agent has its own address, `POST /agents/{name}`, and `GET /agents` lists them. `keystone ask` and `ks.ask` take `agent=`, and use the first of `entry:` without it;
- or a **front-door** orchestrator routes between leads. It is an ordinary orchestrator whose members are leads:

```yaml
agents:
  front_door:
    kind: orchestrator
    router: { model: small }             # fast path: plainly-one-lead questions go straight there
    members: [shop_lead, support_lead]
entry: [front_door]
```

## Your own graph as a member

```yaml
agents:
  forecast:
    kind: graph
    graph: shop_forecast.graph:build     # returns a compiled LangGraph graph
    description: Demand forecast for a product and horizon.
    input:  { need: messages }           # how a delegation maps into the graph's state
    output: { report: final_report }     # which state key holds the result
```

## A remote agent as a member

```yaml
agents:
  partner:
    kind: remote
    a2a:
      url: https://partner.example.com/a2a/clerk
      auth: service:env:PARTNER_KEY      # or: principal (the person's own token), none
```

Its card is read before the first question, and becomes the description unless you write one. Its replies reach your model fenced as data. See [A2A](a2a.md).

## Workers, teams and agents as tools

Some agents are better as tools than as members: the caller wants a finished thing back, not a report to reason over.

```yaml
agents:
  summariser:
    kind: worker
    description: Sums up a text in three sentences.
    as_tool: { name: summarise, returns: text }     # its name as a tool, and what it gives back
```

`as_tool:` only names it. The tool itself is made in Python, and works in any LangChain agent:

```python
from keystone.agents import agent_as_tool

summarise = agent_as_tool(ks.agent("summariser"), ks.builder)
```

## Many people at once

Each run has a context of its own (who asks, what is held, whose turn it is), and each call of a member a part of it. Two people, or two nested teams, never share one, so one process can work for many.

## Changing agents while it runs

`keystone dev` reads your edits before the next question. In a running app, use new versions: [Changing agents while the app runs](editing-agents.md).
