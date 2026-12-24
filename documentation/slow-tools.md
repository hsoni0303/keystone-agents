# Going on while a slow tool works

Some tools take a minute: a deep search, a data task, a slow server. Normally the agent waits for each call. Name such a tool under `slow`, and the agent goes on with what doesn't need it. What the tool brings is read as soon as it is there.

```yaml
agents:
  curator:
    kind: worker
    model: main
    tools: [count_objects, visitors_by_room, visitors_by_hour]
    slow: [count_objects]
```

| Setting | Default | What it does |
|---|---|---|
| `slow.tools` | – | the tools it does not wait for; a list alone means these |
| `slow.after_seconds` | 2 | how long a call is waited for first. One that is back by then is answered as always |

Whoever writes a tool can mark it: `@tool(meta=ToolMeta(slow=True))`. It is then slow for every agent that has it.

## What happens

1. The agent calls `count_objects`. After two seconds it is told: still at work, as `job1`.
2. It goes on with other tools.
3. Before its next step after the count is there, it reads the result. It is held and cited like any other.
4. With nothing else to do, it calls `wait_for_results`, a tool it has for this. The wait ends when something is there, when a message comes, or when time is up.

If it hands in its answer while something is still at work, the answer comes back once: it can wait for the result, or hand in the same answer again.

## When it is worth it

It saves time when **the slow tool and the other work both take long**. It costs one or two model calls more.

One question to a real model (2026-12-23, three runs each, every answer right), with a count that takes 40 seconds:

| The other tools | With `slow` | Without |
|---|---|---|
| answer at once | 52, 56, 59 s | 49, 49, 67 s |
| take 12 seconds each, one after the other | 51, 59, 62 s | 70, 74, 77 s |

So leave it out where the rest of the work is quick. Several calls that don't need each other run at the same time without it: a model makes them in one step.

## Good to know

- **Only tools that read.** One that writes, asks the person, delegates or finishes is always waited for; `keystone check` says so if you name it. A tool of an MCP server isn't known to the check: if it writes, it is waited for.
- **Nothing goes on behind the agent.** When it ends, pauses for the person or is stopped, what is still at work is stopped too. If it goes on later, it is told what was cut off and can call again.
- **Members** have their own `slow`. A lead doesn't need it for its team: `delegate` already runs members side by side.
- **Events:** `keystone.tool.left_at_work` (`name`, `tool`) and `keystone.tool.came_back` (also `seconds`).
- `features.slow_tools: false` switches it off, for the app or for one agent.

## Ours, the libraries', your own

Deep Agents has [async sub-agents](https://docs.langchain.com/oss/python/deepagents/async-subagents) for whole agents that work in the background on a LangGraph server. Some models have it built in ([Claude](https://platform.claude.com/docs/en/agents-and-tools/tool-use/async-tools), [OpenAI](https://developers.openai.com/api/docs/guides/async-tool-calling)); ours works with any model that calls tools. Your own: a tool that starts the work and one that asks for its result.
