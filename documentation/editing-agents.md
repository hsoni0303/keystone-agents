# Changing agents while the app runs

You wrote your agents in `keystone.yaml`, and the app is in use. Now a prompt needs a better sentence. You can change it without a restart: the next question uses the new version, and questions being worked on finish with the old one. Every version is kept, so you can go back.

## Set it up

```yaml
storage:
  url: env:KEYSTONE_DATABASE_URL     # versions are kept here and shared by all servers
server:
  agent_editors: [keeper]            # the roles that may change agents over HTTP
```

Without `storage:` editing works too, but the versions end with the process. Without `agent_editors` nobody can edit over HTTP. The roles come from your auth provider ([server](server-and-ui.md)).

## In Python

```python
clerk = ks.agent("clerk").model_copy(update={"prompt": "You lend books. Be brief."})

saved = await ks.update(clerk, by="ada", note="shorter answers")   # saved.version == 1
await ks.compare("clerk", 0, 1)        # [Change(field="prompt", before="…", after="…")]
await ks.versions("clerk")             # who, when, why; version 0 is the one in your files
await ks.roll_back("clerk", 0, by="ada", note="too brief")
```

| Call | What it does |
|---|---|
| `ks.update(spec, by=, note=, based_on=)` | Checks the agent, tries to build it, and makes it the current version. A new name makes a new agent |
| `ks.problems_with(spec)` | What would keep it from being saved. Nothing is changed |
| `ks.versions(name)`, `ks.compare(name, a, b)` | The history, and which fields differ |
| `ks.roll_back(name, version, …)` | Brings an earlier version back, as a new one. `0` is the version in your files |
| `ks.remove(name, …)` | Takes away an agent that is not in your files. One that is loses its edits |

`based_on` is the number of the version you started from. If somebody saved another one since, you get `SpecChangedError` and nothing is overwritten.

## Over HTTP

```bash
curl $APP/agents/specs/clerk                       # "version": 3, "spec": {"kind": "worker", "prompt": "…"}
curl -X POST $APP/agents/specs/check -d '{"name": "clerk", "spec": {…}}'
curl -X PUT  $APP/agents/specs/clerk -d '{"spec": {…}, "based_on": 3, "note": "shorter answers"}'
curl -X POST $APP/agents/specs/clerk/rollback -d '{"version": 2, "based_on": 4}'
```

(Add your sign-in and `Content-Type: application/json`.)

| Route | |
|---|---|
| `GET /agents/specs` | Every agent: `source` (`files`, `edited` or `database`), its version, who changed it last. `lasting: false` means there is no database |
| `GET /agents/specs/{name}?version=` | The agent as data, the way you would write it in YAML. `fixed` says why, if it can only be changed in code |
| `POST /agents/specs/check` | All problems of a draft at once, and what it would change |
| `PUT /agents/specs/{name}` | Save. Send the whole `spec`, and the `version` you read as `based_on` (leave it out for a new agent) |
| `GET …/versions`, `GET …/compare?before=1&after=3` | History and differences |
| `POST …/rollback`, `DELETE …` | Go back; delete an agent that is not in your files |

Errors: `409 agent.changed` (somebody was faster: read again), `422 agent.invalid` with a list of `problems`, `403 feature.off`.
`GET /capabilities` has `agent_editing`, so a client can hide its editor.

### What may be written over HTTP

A spec can name code to import and files to read. Over HTTP that would let an editor run anything on your server, so a draft may only name what your project already has:

- **Allowed:** texts, limits, switches, `tools:` by name, `members:`, `model:` by name, `knowledge:`, skills of the pack, `filesystem: state` or `store`, and an MCP server with scopes that an agent in your files already uses.
- **Refused:** `middleware:`, tools with settings or `import:`, `graph:`, remote agents, a `schema:` of your own, prompt *files*, folders, a sandbox shell.
- What the agent has from your files stays. You can edit the prompt of an agent with `middleware:`; just send the middleware back unchanged.

A value from `env:` or `secret:` is shown and stored as `{"$from": "env:LOCK_KEY"}`, never as the value itself.

An editor can give an agent any tool that keystone brings along, such as `data_task` or `fetch_page`. If nobody should have one, switch it off for the whole app: `features: {sandbox: false}`.

## From the terminal

```bash
keystone agents versions clerk -p my-project
keystone agents rollback clerk 0 -p my-project --note "answers got worse"
```

Running servers use it from the next question on.

## Files and edits together

Your files are the base. An edit takes the place of the file's version until you roll back to 0.

| Something happens | What becomes of it |
|---|---|
| You change the file after an edit was saved | The edit stays in use. The log warns, and the agent has `file_changed: true`. Roll back to 0 to use the file |
| You take the agent out of the file | An edited one stays, as an agent of the database. `ks.remove(name)` ends it |
| An edit doesn't fit the project any more (you removed its tool) | It is set aside: the file's version is used, or the agent is missing if there is none. The app runs on; the log, `ks.problems()` and `set_aside` in `GET /agents/specs` say why |

## Running and waiting questions

A run keeps the version it began with, for its whole team:

- while it works, whatever you save meanwhile;
- when it waits for a person, even if the answer comes days later, after a restart, or on another server;
- when its server dies and another goes on with it.

One case is different: the version can't be built again, because it held Python objects that are gone or names a tool you removed. Then the run goes on with today's version, and `keystone.agent.replaced` names the agents. If there is no such agent today either, the run can't go on.

What is *not* part of a version: the pack's texts, the content of skill folders, and the code of tools and middleware. A prompt file is: its text is copied when it is read.

## What can't be saved in a database

Agents made in Python can hold functions, classes or model objects. Those have no written form, so `ks.update` refuses them when there is `storage:`, and names each. Give them by name instead:

```python
from keystone.tools import tool

Keystone([Worker(name="clerk", tools=["loans"])], tools={"loans": loans}, storage={"url": …})
```

## A store of your own

`ks.registry.store = MyStore()`, with the four methods of `keystone.core.SpecStore`: `revision`, `latest`, `versions`, `add`. `revision` is asked before every question, so make it quick.
