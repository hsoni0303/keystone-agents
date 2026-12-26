# Deploy

What to run and set when real people use your agents. To start with a server and a database in containers, see [In containers](#in-containers).

## What runs

| Part | When you need it |
|---|---|
| `keystone serve`, or your own FastAPI app with `create_app` | always; one process or several |
| Postgres | when chats and runs must survive a restart, and for more than one server ([storage](storage.md)) |
| A model server, or a provider's API | always; anything with an OpenAI-compatible API, or any LangChain chat model |
| `keystone mcp accept <server>` | when agents use somebody else's MCP server, and after its tools changed ([tools](tools.md)) |
| `keystone mcp serve <folder>` | when agents read an API of yours over MCP ([tools](tools.md)) |
| Docker or Podman | for data tasks and an agent's own [computer](computer.md) in a container |
| A web server in front (nginx, Caddy, a load balancer) | for HTTPS and your front end |

## Before people use it

1. **Check the project:** `keystone check` finds every problem at once, packages that are not installed among them.
2. **Sign-in.** Replace `server.auth: dev`, which believes whoever says who they are, by [your own provider](server-and-ui.md#who-is-asking). Add `again` if work goes on while people are away. Behind a real host name `dev` refuses everybody with `auth.not_local`.
3. **A database:** `storage: {url: env:KEYSTONE_DATABASE_URL}`.
4. **Secrets** come from the environment (`env:NAME`) or a secrets folder (`secret:name`), never from `keystone.yaml`. `keystone check` warns (`config.typed_secret`) when one is typed into it.
5. **Who may what:** `server.feature_roles`, `server.agent_editors`, and `features:` for what nobody should have.
6. **The front end's address** in `server.cors_origins`, if it is served from somewhere else. With `*` any website may ask, but never with the person's cookies.
7. **A shared folder** for `var/` when there are several servers: attached files, files agents made and the index of documents lie there.
8. **Containers for people outside your team:** `sandbox: {docker: {runtime: runsc}}`, and the same under `computer:`, put a second kernel (gVisor) between the code and your host. Keep gVisor at its latest release ([why](computer.md#a-container-the-default)). Once people sign in, `keystone check` warns (`containers.plain`) until you have chosen: `runsc`, or the plain one by name (`runc`; with Podman often `crun`), which is enough when only your own team can sign in.

`server.host` is `127.0.0.1`, so only the same machine reaches it. Behind a web server that is right; in a container, set `0.0.0.0`.

9. **Spare sandboxes** if people often wait for data tasks: `sandbox: {ready: 2}`, and more machines under `sandbox.places` ([sandboxes](sandboxes.md)).

10. **Limits for each person**: `server.limits` ([how much one person may ask](limits.md)).
11. **Small web apps**, if agents make them: give pages a second host name (`server.pages.url`), let the proxy pass only `/pages/` on it, and set `server.pages.key` when several servers answer ([small web apps](apps.md)).
12. **Live calls**, if people talk with the agents: let the proxy pass WebSockets on `/calls/line`, and don't let it cut quiet connections before a minute. Only pages from the server's own host or in `server.cors_origins` may call. `keystone serve` caps messages at 64,000 bytes and doesn't compress them; a server of your own should do the same (uvicorn: `ws_max_size=64000`, `ws_per_message_deflate=False`).

## In containers

`deploy/server` has a Dockerfile for the server, and a compose file that runs it with Postgres on one machine:

```bash
mkdir -p my-project/var          # what people attach and agents make is kept in a volume there
cd deploy/server
KEYSTONE_PROJECT=/path/to/my-project DB_PASSWORD=... docker compose up -d --build
curl localhost:8080/ready
```

- Your project is mounted read-only and names the database: `storage: {url: env:KEYSTONE_DATABASE_URL}`. Pass the other variables it reads under `environment:`.
- The server runs as a user without rights, can write only to `var/` and `/tmp`, and listens on this machine only.
- `--build-arg EXTRAS=all` installs every optional part. Without it: server, storage, MCP, A2A, monitoring, files and web pages.
- **Data tasks and an agent's computer** start containers of their own. A server inside a container can't, and giving it Docker's socket would give it the whole machine. For computers, start containers that [stand ready](computer.md#containers-that-stand-ready). Name a machine that can under `sandbox.places` ([sandboxes](sandboxes.md)), or run keystone outside of a container.
- **No image is published yet**; you build it from a copy of the repository.

## Restarts and new versions

- **Stop** the server with the usual stop signal. It refuses new runs and gives those under way `server.stop_seconds` (30) to finish. With a database, the others go on afterwards, on another server or on this one once it is back; without one, they are lost. Give your service manager a little more time than that before it kills the process.
- **Upgrade** by starting the new version: tables are brought up to date at the start, and what they hold is kept. To do it yourself, set `storage.migrate: false` and run `keystone migrate`.
- **`GET /ready`** answers 503 while a server stops, or when its database or a model doesn't answer. Point your load balancer at it.
- **Agents** can change without a restart: [Changing agents](editing-agents.md).

## What the server sees to

- Every answer carries strict security headers. Files are sent as downloads that a browser won't run.
- A request larger than the largest file allowed is refused, and so is a question over `server.max_question_chars`.
- Calls to one model server share a queue: fair between people, and work that runs by itself comes last. It follows how busy the server says it is.

## How many people one server carries

`keystone serve` is one process and uses one processor core. Most of a question's time is spent waiting for the model, so one process holds many questions at once; what counts is how many **end each second**. Measured on 2026-12-24 with a model that only takes its time, two model calls and one tool for each question, and Postgres on the same machine:

| Servers | People asking at once | Questions answered a second | Time until a question begins (half / 95% of them) |
|---|---|---|---|
| 1 | 20 | about 5.5 | 0.4 s / 0.6 s |
| 1 | 100 | 7.5 | 4.2 s / 9.6 s: too many for one |
| 4 | 100 | 23 | 0.4 s / 0.9 s |

- **How to reckon:** a question of this size takes about 0.15 seconds of processor time; one with ten tool calls takes several times that. If 50 people each ask one such question a minute, one process has room to spare.
- **More people:** start more servers on the same database. Nothing else changes.
- **The model is nearly always the narrower place.** `max_in_flight` and `when_busy` ([settings](configuration-reference.md)) say how many calls a server sends at once, and each keystone server counts its own.
- **Memory** stayed between 240 and 246 MB for one server over 4,500 questions in about 20 minutes, and none of them failed.
- **A long chat costs a little more with each question,** because its state is read and saved whole: with 200 earlier questions one took about 0.2 seconds of processor time more. The model reads no more than before: what is sent of earlier questions has a limit of its own (`context.earlier` in the [settings](configuration-reference.md)).

To estimate capacity on your own hardware, start with one server and increase the number of simultaneous users.
Record throughput and the median and 95th percentile wait times. Repeat with longer chats to measure the cost of loading and saving conversation history.
