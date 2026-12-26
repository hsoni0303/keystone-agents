# Observability

See what your agents do, what it costs, and what people think of the answers: traces, metrics, logs, feedback and judges. **Everything is off until you name it**, and nothing here changes what an agent does.

```bash
pip install "keystone-agents[observability]"     # traces, Langfuse and metrics; logs, feedback and judges need nothing
```

```yaml
# keystone.yaml: take the lines you want
observability:
  environment: production
  traces: {endpoint: "http://localhost:4318"}
  metrics: {}
  logs: {}
  feedback: {readers: [team_lead]}
  judges: {rules: [faithful, answers]}
```

That is all: `keystone serve`, `keystone dev` and `keystone ask` pick it up, and `keystone check` says what is wrong with it. In Python, without a project file:

```python
from keystone.observability import Observability, ObservabilityConfig

observed = Observability(keystone, ObservabilityConfig(traces={"endpoint": "http://localhost:4318"}))
...
await keystone.close()       # sends what is still held
```

With a project file, `observe(keystone)` switches on what the file says.

| You want to know | Use |
|---|---|
| why this one answer took a minute, or went wrong | traces |
| how the whole service does, and to be woken when it doesn't | metrics |
| what happened at 14:05, in the tools you have | logs |
| whether people are content | feedback |
| whether answers are right when nobody complains | judges |
| whether a change made the agents better, before people see it | [evals](evals.md) |

## Traces

One trace a run. Each agent at any depth, each model call, each tool call and each check of a draft is a span in the one it belongs to:

```text
invoke_agent librarian
├─ chat <model>
├─ execute_tool branch_figures
├─ chat <model>
└─ execute_tool submit_report
   └─ keystone.check report
```

They go over OTLP/HTTP to anything that takes it: an OpenTelemetry collector, Tempo, Jaeger, Datadog, Langfuse. Names follow OpenTelemetry's conventions for generative AI (`gen_ai.*`); those are still marked "in development", so names may change with them. What they have no name for is under `keystone.*`.

- **A run stays one trace**, also when its person answers a question in between, or when another server takes it over. The trace's id follows from the run's: `trace_id_of(run_id)`.
- **What was asked, read and answered is not sent** unless you say `content: true`. Without it you get names, times, counts and outcomes.
- **People and chats are codes**, the same for the same person each time. Set `salt: env:NAME`, so that nobody can find a person by trying ids. `ids: clear` sends them as they are.
- **Fewer traces:** `sample: 0.2` traces a fifth of the runs, each whole.
- **A collector that is down** costs a run nothing: spans are sent by a thread of their own, and dropped when its queue is full.

| `traces:` | Default | What it does |
|---|---|---|
| `endpoint`, `headers`, `timeout` | what the `OTEL_EXPORTER_OTLP_*` variables say | where to, with which key |
| `content` | `false` | send texts too, each up to `content_chars` (8000) |
| `exporter` | | your own: `{impl: pkg:Exporter}`, an OpenTelemetry `SpanExporter` (gRPC, Kafka, a file) |
| `provider` | `own` | `app`: use the tracer provider your app has set up |

**What it costs.** Measured with scripted models, a lead and one member, 12 spans a run: about 15 ms of processor time and 5 KB sent for each run, some 1.2 ms a span. With `content: true` about 25 ms. The machine was busy, so take a few ms either way as noise.

## Langfuse

```yaml
observability:
  langfuse:
    host: http://localhost:3000
    public_key: env:LANGFUSE_PUBLIC_KEY
    secret_key: env:LANGFUSE_SECRET_KEY
    content: true          # default false
    keep_days: 30          # default: they stay
```

The same traces, and each thumb, problem report and grade as a score at its trace. It works beside `traces:`, and each destination has its own `content`. A score that couldn't be sent is sent later.

> **`keep_days` deletes from the keys' whole Langfuse project**, not only what this app sent. Set `environment` and it keeps to that one; or give the app a project of its own.

## Metrics

`GET /metrics`, for Prometheus:

| Name | Says |
|---|---|
| `keystone_runs_total`, `keystone_run_seconds`, `keystone_runs_running` | questions by agent, workspace and outcome, how long, how many now |
| `keystone_run_errors_total` | failed runs, by the code their person saw |
| `keystone_agent_calls_total`, `keystone_agent_call_seconds` | questions put to members |
| `keystone_model_calls_total`, `keystone_model_call_seconds`, `keystone_model_first_token_seconds` | calls to each model |
| `keystone_model_tokens_total` | tokens by model, agent and `direction`: `in` (`cached` and `stored` among them), `out` (`reasoning` among them) |
| `keystone_model_cost_total` | what the calls cost, by model and agent, in the project's currency; only for models with a [`price`](bounds-and-aim.md) |
| `keystone_model_queue_running`, `_waiting`, `_capacity`, `keystone_model_wait_seconds` | the queue before each model server |
| `keystone_tool_calls_total`, `keystone_tool_call_seconds` | tools, by outcome; `refused` is a tool that answered that it did not do it, `failed` one that broke |
| `keystone_check_refusals_total`, `keystone_answers_flagged_total` | drafts the checks refused, answers that went out with a warning |
| `keystone_sandboxes`, `keystone_sandbox_tasks_waiting`, `keystone_sandbox_place_left_out` | [sandboxes](sandboxes.md) by place and `use` (`ready`, `running`, `chats`), tasks that wait for one, places not used now |
| `keystone_sandbox_moves_total`, `keystone_sandbox_failed_starts_total` | work that went on in another sandbox, by `why`; sandboxes that didn't start |
| `keystone_scores_total` | thumbs, problems and grades |
| `keystone_context_tokens_cleared_total`, `keystone_events_total` | old results cleared, all of keystone's events by type |
| `keystone_http_requests_total`, `keystone_http_request_seconds` | requests by route and status |

The label `agent` is `none` for model calls beside a run (naming a chat, sorting mail, learning for memory) and `voice` for speech. No label ever holds a person, a chat or a run. After `most_values` (100) different names a label says `other`, so the page can't grow without end. Scrapers that ask for OpenMetrics get exemplars: from a slow bar in Grafana to the trace behind it.

**The trace goes along** (W3C `traceparent`) to MCP servers marked `trusted` and to A2A agents that are asked as the person, so their work shows up in the same trace. Others don't get it: it would let them link all calls of a question. `trace: true` or `false` on the server or agent changes that.

**A caller's own trace is linked.** A request to `keystone serve` that carries a `traceparent` gives the run a link to that trace. The run keeps a trace id of its own, because later parts of it (an answer to its question, a grade, another server taking it over) must find it again.

`metrics: {token: env:METRICS_TOKEN}` asks for a bearer token. Without one, anybody who reaches the address reads the numbers: keep the route inside, or set it. Scrape each server by its own address, not through the balancer.

## Logs

`logs: {}` makes every line of the process one JSON object, your own `logging` calls and other libraries' included. Written while an agent works, it carries the `run`, `chat`, `user`, `agent`, `call` and `trace_id`:

```json
{"time": "2026-05-04T09:12:31.402+00:00", "level": "info", "logger": "keystone.work", "message": "tool called", "service": "keystone", "run": "…", "chat": "…", "agent": "librarian", "trace_id": "…", "kind": "tool", "name": "monthly_loans", "outcome": "ok", "ms": 3}
```

Questions and answers are never logged. When a tool breaks, its exception is, words and trace: raise it with words that hold nothing of what was asked or found. Secrets are taken out of each line: those your settings and environment hold, wherever they turn up, and whatever has the shape of a key or a token. A secret that is neither known nor looks like one can't be found, so don't log what you wouldn't show.

What people search for stays out of the log: lines of `httpx`, `mcp`, `urllib3` and the clients of Anthropic, OpenAI and Groq that would hold whole addresses or messages are left out, unless your app sets the level of those loggers itself.

| `logs:` | Default | What it does |
|---|---|---|
| `format` | `json` | `text`: lines for a terminal |
| `level` | `KEYSTONE_LOG_LEVEL` | what is written |
| `file`, `keep_days` | stderr, 14 | a file, a new one each day |

## Feedback

`feedback: {}` keeps each answer for 90 days (`keep_days`) and lets its person say what they think. With `storage:` they are in Postgres, without it in memory.

| Route | What it does |
|---|---|
| `PUT /threads/{thread}/answers/{answer}/feedback` | `{"rating": "up"}` or `"down"`, with a `note` and `reasons` if wanted. A second one replaces the first |
| `DELETE …/feedback` | takes back all that was said of it |
| `POST …/problem` | "report a problem", with a `note`. Gives a `code` the person can pass on |
| `GET /threads/{thread}/feedback` | what was said in this chat, to show the thumbs again |
| `GET /review` | for the roles in `readers`: answers of their workspace that a person or a judge found wrong |
| `GET /review/{code}` | one of them, by the code the person passed on, with its steps and the questions asked before it in the chat |

`{answer}` is the id of the answer's message in your app, or the run's id. Only its own person can rate an answer. A reviewer sees what was asked and answered, not by whom; nobody is a reviewer until you name a role. Tell your people that this is so. `wrong` says in few words what speaks against an answer, and [`keystone eval collect`](evals.md#from-a-wrong-answer-to-a-case) makes test cases of them.

- **What the checks sent back** is a sign of trouble too, though the person never saw it. `GET /review?sent_back=true` lists those answers as well; `sent_back` names the checks. `keystone eval collect --sent-back` makes cases of them.
- **Tell the agent at once:** with `feedback: {tell_agents: true}`, the note a person writes against an answer goes along with their next question in that chat. Without it, only people read it.
- **Taken back is gone:** the note and the reasons are deleted, not only hidden, and so is the score in Langfuse. A trace can't be changed: with `traces: {content: true}`, a note that went out with one stays where your traces are kept, until they are deleted there.
- **An incognito chat:** its answers can be rated, but neither the question, the answer nor what was read is kept for it. A reviewer sees only what the person wrote in the note.

## Judges

A judge is a model that reads a finished answer and says whether it meets **one** criterion. Judges work away from the runs: no person waits for one, and their calls queue behind those people wait for.

```yaml
observability:
  judges:
    rules: [faithful, judges/plain_words.md]
    sample: 0.25           # of the runs, for each rule
    model: small           # default: the default model
```

| Built in | Asks |
|---|---|
| `faithful` | does everything it states follow from what the agents read? |
| `answers` | does it answer the question? |
| `in_scope` | was what isn't the agent's to do declined, and the rest not? |
| `satisfied` | does the person seem content, by this question and those before it? |

Your own is a text file; its name is the score's name:

```markdown
---
needs: [evidence]     # shown beside question and answer: evidence, scope, earlier
sample: 0.1
---
The answer says from which month its figures are.

- It is not met when a figure stands without its month.
- Whether the figure is right is not for you to say here.
```

Or a function, from openevals, LangSmith or your own code, or a class with `name`, `grade(case)` and `fingerprint()`:

```yaml
    rules:
      - {impl: keystone.judges:Evaluator, config: {name: concise, call: my_evals:concise}}
      - {impl: my_evals:HouseStyle}
```

- **The verdict** is `met`, `not_met` or `cannot_tell`; the last gives no score. Each grade says why, and carries a mark (`by`) that changes with the model, its settings or the words of the rule: grades with different marks came from different judges.
- **Which runs** is settled by a hash of the run, for each rule apart. Failed runs and incognito chats are never graded.
- **Where it works:** in the server, or with `in_server: false` in a process of its own, `keystone judges --watch`. That needs `storage:`. Several may run; each answer is graded once.
- **A judge can be wrong.** Read what it finds at `GET /review` before you trust its numbers, and compare it with your own view on some answers first. The built-in ones have only been tried on a few planted cases, not measured against people.
- What stands in an agent's own instructions is not evidence. If yours hold facts that answers repeat, `faithful` may refuse them.

## Dashboards and alerts

`deploy/observability/` has a compose file with Prometheus, Tempo, Loki, Alloy and Grafana, two dashboards and eleven alerts. Set the project as the file's first lines say, then:

```bash
cd deploy/observability
KEYSTONE_LOGS=/path/to/project/logs GRAFANA_PASSWORD=... docker compose up -d
```

The alerts' limits are a start: set them by what is normal for you. If you have your own Grafana, import the two files under `grafana/dashboards/`.

## Your own watcher

Everything above is a `Watcher`. Write one to send numbers anywhere else:

```python
from keystone.observability import Watcher, Work


class SlowTools(Watcher):
    def ended(self, work: Work) -> None:
        if work.kind == "tool" and work.seconds > 10:
            print(work.name, work.agent, round(work.seconds))
```

```yaml
observability:
  watchers: [{impl: my_app.watching:SlowTools}]
```

It can be told of `began`, `ended`, `happened` (keystone's events), `requested` (HTTP) and `scored`. It is called while the run works, so answer fast and hand slow work to a task of your own. One that raises is logged, and the run goes on.

## Switching it off for some

`features: {feedback: false, judges: false}` takes both away without changing the rest.

## Not there

gRPC to a collector (bring an exporter), metrics or logs over OTLP, prompts kept in Langfuse, a judge that looks at charts, and one `/metrics` page for several worker processes. If your app has a span open when a run begins, the run's trace links to it; it doesn't become the parent.
