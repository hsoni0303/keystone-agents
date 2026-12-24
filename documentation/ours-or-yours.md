# Ours, the library's, or your own

keystone comes with a part for everything an agent needs in production. None of them is forced on you. For each one you can use ours, the one LangChain, LangGraph or Deep Agents has, or one you wrote.

| Part | Ours (default) | The libraries' | Your own |
|---|---|---|---|
| The whole agent | `kind: worker`, `kind: orchestrator` | `kind: graph` with a `create_deep_agent` or `create_agent` graph, as the agent people talk to or as a member | any LangGraph graph, same way |
| How it ends | a submitted answer, checked, with figures by reference | `answer: text` / `report: text`: it writes plain text. References are still filled in and checks still run; `checks: {}` turns them off | `answer: {schema: my.pkg:MyAnswer}` |
| Instructions | our base prompt, then the pack's and yours | – | `base_prompt:` replaces ours |
| Models | `models:` by name | any LangChain chat model object or `init_chat_model` provider | a `ModelProvider` |
| Keeping prompts in the model's cache | `models.<name>.cache`, for Claude; others do it by themselves | LangChain's `AnthropicPromptCachingMiddleware` under `middleware:` wins over ours | – |
| Another model when one fails or declines | – | LangChain's `ModelFallbackMiddleware` under `middleware:` | your own middleware |
| Many tools | none: `keystone check` warns above 10,000 tokens | LangChain's `ToolSearchMiddleware` under `middleware:` ([how](tools.md#ready-made)) | your own middleware |
| Tools | the prebuilt ones | any LangChain tool or toolkit | a function with `@tool` |
| Delegation | `members:` (checked reports) | `subagents:` (Deep Agents' `task`, isolated or fork) | a tool of your own, `as_tool` |
| The same work for each of many things | `workflow:` on a lead ([guide](workflows.md)) | Deep Agents' [interpreter](https://docs.langchain.com/oss/python/deepagents/dynamic-subagents), a program that starts sub-agents, under `middleware:` | a `graph` member |
| Slow tools beside other work | `slow:` on an agent ([guide](slow-tools.md)) | Deep Agents' async sub-agents, for whole agents on a LangGraph server | a tool that starts the work and one that asks for its result |
| Working together | `together:` on the orchestrator (`ask_again`, `notes`, `board`), off by default | Deep Agents' background sub-agents take follow-ups on a LangGraph server (`update_async_task`); its plain `task` starts anew each time | a tool of your own under `tools:` |
| Planning | `planning: auto` | `planning: off` and `TodoListMiddleware` under `middleware:` | your own middleware |
| What a question may cost | `limits.cost`, `limits.tokens`, `spending:` ([guide](bounds-and-aim.md)) | a gateway such as LiteLLM in front of the model; `ModelCallLimitMiddleware` under `middleware:` counts calls | prices from a function: `ks.spending.price_of = my_prices`; kept where you like: `ks.spending.store = MyStore()` |
| Advice from a stronger model | `advisor:` ([guide](bounds-and-aim.md)) | Deep Agents' `subagents:` with another `model` | a tool of your own |
| What a good answer has | `answer.rubric`, `report.rubric` ([guide](bounds-and-aim.md)) | an openevals or LangSmith evaluator as a criterion, through `keystone.judges:Evaluator` | `{impl: my.pkg:MyJudge}` as a criterion |
| Files and shell | attached files by `read_attachment` | `filesystem: state`, `store`, `./folder`, `sandbox` or `computer` (the last two add `execute`) | `filesystem: {backend: {impl: my.pkg:Backend}}` |
| Skills | [skills](skills.md) people write themselves | an agent's `skills:` (SKILL.md folders) | `Skills(store=...)` |
| Long chats | records of earlier questions, old results cleared and readable again | `context: {summary: {enabled: true}}`: text summaries | `context.earlier.enabled: false`, `context.budget.enabled: false`, your middleware |
| Large results | set aside, still citable (`offload`) | – | `context.offload.enabled: false` |
| Approval | tools that write wait; `approval:` adds more | `HumanInTheLoopMiddleware` under `middleware:` | your own middleware |
| What a person allows, is asked about or rules out | `approvals:` ([guide](rules.md)) | `interrupt_on` with `when` decides for everybody, not for each person | your own middleware; or ours, kept where you like: `ks.rules.store = MyStore()` |
| Requests somebody else approves | `draft_request` and `requests.yaml` ([guide](requests.md)) | – | a tool of `risk: write` that posts to your own approval system; or ours, kept where you like: `ks.requests.store = MyStore()` |
| Code | `data_task` in a container; when it fails the task goes on in another ([guide](sandboxes.md)) | `filesystem: sandbox` with `execute`; any Deep Agents sandbox provider as `sandbox: {backend: {impl: …}}`, for all or for one of `sandbox.places` | same |
| Channels, and threads an agent opens | `channels:`, `open_thread`, `open_channel` ([guide](channels.md)) | Deep Agents' `task` works inside the same chat: use `subagents:` for that | `Channels(ks, store=MyStore())`; or a tool of your own that posts to your app |
| A to-do list shared with a person | `todos:`, `add_todo`, `todos`, `report_todo`, `change_todo` ([guide](todos.md)) | `TodoListMiddleware` is the agent's own plan inside one run, not a person's list | `Todos(ks, store=MyStore())`; or a tool of your own on the list people already use |
| A computer with a browser, a terminal and a screen | `computer: [browser, terminal, screen]`, in a container or on a server you give ([guide](computer.md)) | `filesystem: computer` puts Deep Agents' file tools on it; browser tools of LangChain or an MCP server work as any tool | a `keystone.computer.Machine` as `computer: {machine: {impl: …}}` |
| Web search | five providers | any LangChain search tool as `web.search.tool` | a registered provider |
| MCP | results held, whole lists, one session per question | tools of `langchain-mcp-adapters` passed as `tools=` | – |
| Searching documents | `knowledge:` with `sources`: words, meaning, a second look, and reading on in what was found | `retriever:` any LangChain retriever; `embeddings:` any LangChain embeddings; ours as a retriever with `as_retriever` | `order: {impl: …}`, or a retriever of your own |
| Deep research | `research:`: code searches and reads, notes are found again in their source ([guide](research.md)) | LangChain's recipe with Deep Agents as a `kind: graph` member | `research.member`: a worker with your tools; or another library as a tool |
| Files agents make | `make_artifact`: the writer drafts, code checks and makes them | files written by Deep Agents' file tools or in its sandbox stay in the agent's `filesystem` | a kind of your own under `artifacts.kinds`, or a tool that calls `deliver`; `enabled: false` takes a kind away |
| Diagrams | the kind `diagram`: boxes and links by the writer, places by code ([guide](diagrams.md)) | Mermaid's or Graphviz' own program behind the same draft and checks (`artifacts.kinds.diagram.import`) | a kind of your own; `artifacts.kinds.diagram.enabled: false` takes ours away |
| Small web apps | `artifacts.kinds.app`, tried in a browser with `artifacts.browser: docker` ([guide](apps.md)) | none; a page an agent writes into its `filesystem` is only a file | a subclass of `AppKind` or a kind of your own; `browser: {impl: my.pkg:Browser}` |
| Memory of a person | `memory:`: meanings, profile, past chats, theirs to see and change ([guide](memory.md)) | Deep Agents' memory files: `filesystem: store` with `MemoryMiddleware`; a memory library's tools under `tools:` | a `MemoryKind` under `memory.kinds` |
| Mail and calendars | `connectors:` with IMAP, CalDAV, Google and Microsoft; agents draft, the person sends ([guide](connectors.md)) | LangChain's Gmail or Office 365 toolkits under `tools:`. They act with the one account you give them, and sending waits for a yes only if you ask for it with `approval:` | a `Connector` under `connectors.providers` |
| Voice | `voice:` with `provider: openai` or `qwen` ([guide](voice.md)) | any server with OpenAI's speech routes | `provider: {impl: my.pkg:Ears}`, or `Voice(ks, stt=…, tts=…)`; or hear in the client and send `forwardedProps.spoken` |
| Live calls: who speaks | loudness and pitch above the room's own, no package ([guide](live-calls.md)) | – | `voice.calls.activity: {impl: …}` around Silero VAD or any other |
| Live calls: when they are done | 0.7 s of quiet | – | `voice.calls.turn_end: {impl: …}` around Smart Turn |
| Live calls: transport | a WebSocket on the server | Pipecat's transports, with a `Line` of some 30 lines | any `Line`, given to `app.state.calls.take(ticket, line)` |
| Chat apps | `chat_apps:` with Telegram ([guide](chat-apps.md)) | – | `kind: {impl: my.pkg:TeamChat}`; links kept where you like: `ChatApps(ks, store=MyStore())`; or your own bot over AG-UI or A2A |
| What is seen of runs | `observability:`: traces, metrics, logs, feedback ([guide](observability.md)) | any OpenTelemetry collector or Langfuse gets them; LangSmith works through its own environment variables | a `Watcher` under `observability.watchers`, or your own span exporter |
| Judges of finished answers | four rubrics, or a text file of yours | openevals and LangSmith evaluators through `keystone.judges:Evaluator` | a class with `name`, `grade` and `fingerprint` |
| Evals | `keystone eval` ([guide](evals.md)) | evaluators of openevals under `checks:`; `Function(ask)` asks a graph of any framework | a `Target`, a check, a `Judge` |
| Lessons for an agent | `keystone improve` ([guide](improve.md)) | another optimizer behind a `Writer`; lessons written by hand under `lessons:` | a class with `propose` |
| Telling people outside the app | the list at `GET /notices` ([guide](notices.md)) | – | `notices.deliver`: a class with your mail or push |
| A brief each morning | keystone's sections ([guide](brief.md)) | – | `brief.own`: a question or code for each section; your own `Briefs.sources` |
| Chat storage | in memory, or Postgres with `storage:` ([guide](storage.md)) | any LangGraph checkpointer (`checkpointer=`) and store (`store=`) | same |
| Everything else | – | **any** LangChain or Deep Agents middleware under `middleware:` | any `AgentMiddleware` |

## Middleware from YAML

```yaml
agents:
  planner:
    kind: worker
    model: main
    middleware:
      - langchain.agents.middleware:TodoListMiddleware
      - impl: langchain.agents.middleware:SummarizationMiddleware
        config: {model: small, trigger: [tokens, 60000], keep: [messages, 20]}
      - impl: my_project.middleware:WorkingHours
        config: {opens: "09:00"}
```

- `model` and `summarizer` may be the name of one of your `models:`. A middleware that needs a model and isn't given one gets the agent's.
- One that needs a `backend` gets the agent's files.
- A pair is written as a list: `[tokens, 60000]`.

## Files

```yaml
filesystem: state                 # files of this chat
filesystem: store                 # the person's own files, kept between chats (give Keystone a `store=`)
filesystem: ./notes               # a folder on this machine; each change waits for the person's approval
filesystem: sandbox               # a container for this chat, with a shell
filesystem: {backend: folder, path: ./notes, changes: never, tools: [ls, read_file, grep]}
```

`changes` is `ask`, `allow` or `never`: `ask` for a folder, `allow` for the others. The chat's sandbox ends after its profile's `timeout_s` (`sandbox.profiles.files`); the next one starts with its files ([sandboxes](sandboxes.md)), and the agent is told.

## What stays the same

What any of these tools return is held like the rest. A number in plain text, such as a command's output or a line of a file, can be given in the answer exactly as it stands there, with its source in brackets: "168 primes (execute: python3 primes.py)". What another agent *writes* is no such source: cite the results it read.
