# Configuration reference: `keystone.yaml`

> Written by `keystone settings` from the models that validate the file, so it can't fall behind them. To renew it, run that command; to see your own plug-ins' sections too, `keystone settings -p <your project>`.

`keystone.yaml` sits at the project root. A large project can split it: every file under `agents/`, `knowledge/` and `workspaces/` is merged in. `keystone check` finds every problem at once, with its line; an unknown key is an error.

- `env:NAME` takes a value from the environment, `env:NAME:-default` with a default, `secret:name` from the secrets folder.
- `KEYSTONE__SERVER__PORT=9000` overrides `server.port`, and so for any other key.
- Paths are relative to the project.
- A dotted setting is nested; `<name>` stands for a name you choose.

## project

The top level of the file.

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `version` | `1` | `1` | the format of this file |
| `default_model` | text |  | the model of agents that name none (default: the first) |
| `packs` | list of text |  | folders with a domain's words and rules |
| `agents` | map |  | the agents, by name |
| `entry` | list of text |  | agents people talk to (default: the first that no other agent has as a member) |
| `plugins` | list of text |  | modules to import first: importing one registers its parts |
| `tools` | map |  | tools of your own by name: `{import: pkg.mod:obj}`, optionally with what it does (`kind`, `risk`, …) |

## features

Each is on unless you turn it off, for the app or for one agent.

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `planning` | true · false | `true` | plans of an orchestrator |
| `router` | true · false | `true` | the fast way to one member |
| `steering` | true · false | `true` | messages while it works |
| `together` | true · false | `true` | members asked again, their notes to each other, and the board |
| `workflow` | true · false | `true` | the same work for each of many things, in phases |
| `research` | true · false | `true` | a question looked into over several rounds |
| `offload` | true · false | `true` | large results set aside |
| `clear_old_results` | true · false | `true` | old results cleared from a full prompt |
| `memory` | true · false | `true` | memory |
| `rag` | true · false | `true` | search in collections of documents |
| `artifacts` | true · false | `true` | files agents make |
| `sandbox` | true · false | `true` | code in a sandbox |
| `browser` | true · false | `true` | the browser of an agent's computer |
| `terminal` | true · false | `true` | the terminal of an agent's computer |
| `screen` | true · false | `true` | mouse and keyboard on the whole screen of an agent's computer |
| `approvals` | true · false | `true` | asking before an action |
| `requests` | true · false | `true` | requests a person sends and another approves |
| `mail` | true · false | `true` | mail |
| `calendar` | true · false | `true` | calendar |
| `voice` | true · false | `true` | hearing what people say, and reading answers aloud |
| `calls` | true · false | `true` | live calls: talking with the agents, and interrupting them |
| `a2a` | true · false | `true` | agents elsewhere |
| `standing` | true · false | `true` | agents that watch or run on a schedule |
| `channels` | true · false | `true` | channels, and chats an agent opens for a piece of work |
| `own_agents` | true · false | `true` | agents that people make for themselves |
| `binders` | true · false | `true` | binders: what a person keeps together for some of their chats |
| `shares` | true · false | `true` | chats shared to be read, with a link |
| `notes` | true · false | `true` | short texts a person keeps |
| `skills` | true · false | `true` | ways of working that a person writes for their agents |
| `preferences` | true · false | `true` | what a person sets for themselves |
| `notices` | true · false | `true` | a list of what happened while a person was away |
| `brief` | true · false | `true` | a short message each morning for who wants one |
| `todos` | true · false | `true` | a to-do list that a person shares with their agents |
| `feedback` | true · false | `true` | thumbs, notes and problem reports on answers |
| `judges` | true · false | `true` | models that grade a share of the answers |
| `chat_apps` | true · false | `true` | talking to the agents from a chat app |
| `folder` | true · false | `true` | a folder of files that all agents of a person share |
| `web` | true · false | `true` | web search and pages |
| `files` | true · false | `true` | attached files |
| `ask_user` | true · false | `true` | asking the person |
| `slow_tools` | true · false | `true` | going on while a slow tool works |
| `calculate` | true · false | `true` | working a figure out from held ones |
| `handoff` | true · false | `true` | a worker passing a question on |
| `spending` | true · false | `true` | counting what questions use, and the limits on it |
| `advisor` | true · false | `true` | a stronger model an agent asks for advice |
| `sources` | true · false | `true` | what is cited from outside is compared with its source |
| `rubric` | true · false | `true` | answers graded against criteria before they go out |
| `model_queue` | true · false | `true` | one queue for each model server |
| `tool_arg_repair` | true · false | `true` | repairing a local model's tool arguments |

## agents

What every agent has.

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `kind` | text | required | `worker`, `orchestrator`, `graph` or `remote` |
| `description` | text |  | what it is for, as others that may call it read it |
| `model` | any |  | a named model (default: `default_model`) |
| `effort` | `low` · `medium` · `high` |  | how hard the model thinks |
| `prompt` | text |  | its own instructions, added to keystone's: text or a file |
| `for_person` | text |  | added to that when a person asks it and reads the answer: how it talks to them |
| `for_lead` | text |  | added to that when another agent asks it: how it reports |
| `base_prompt` | text |  | in place of keystone's own instructions for the kind: text or a file, with {label} and {description} |
| `skills` | list of text |  | folders of SKILL.md files it opens when it needs one |
| `filesystem` | settings |  | Deep Agents' file tools |
| `filesystem.backend` | `state` · `store` · `folder` · `sandbox` · `computer` · `{impl: pkg.mod:obj}` | `state` | where the files are, or your own Deep Agents backend |
| `filesystem.path` | text |  | the folder |
| `filesystem.changes` | `ask` · `allow` · `never` |  | whether the agent may change files: after the person's approval, freely, or not at all (default: `ask` for a folder, `allow` for the others) |
| `filesystem.tools` | list of `ls` · `read_file` · `write_file` · `edit_file` · `delete` · `glob` · `grep` · `execute` |  | only these of the file tools (default: all the backend has) |
| `subagents` | list of settings |  | Deep Agents' own sub-agents |
| `subagents[].name` | text | required | how the agent calls it |
| `subagents[].description` | text | required | what it is for |
| `subagents[].prompt` | text |  | its instructions |
| `subagents[].model` | text |  | a named model (default: the agent's own) |
| `subagents[].tools` | list of text |  | of the agent's own tools (default: all) |
| `subagents[].mode` | `isolated` · `fork` | `isolated` | `isolated`: it sees only its task; `fork`: the conversation too |
| `tools` | list of any |  | tool names, each optionally with settings: `{name: {...}}` |
| `computer` | list of `browser` · `terminal` · `screen` |  | the parts of a computer it may use, one or several (default: none) |
| `slow` | settings |  | slow tools it does not wait for, as a list or with settings: it goes on, and reads what they bring later |
| `slow.tools` | list of text | required | names of its tools that only read |
| `slow.after_seconds` | number | `2` | how long a call is waited for first |
| `mcp` | settings |  | the MCP server whose tools it has |
| `mcp.server` | text | required | a name under `mcp:` |
| `mcp.scopes` | list of text |  | the scopes asked of a server that sorts its tools by them |
| `mcp.tools` | list of text |  | only these tools, by name (default: all it lists) |
| `advisor` | settings |  | a stronger model it may ask in the middle of its work |
| `advisor.model` | text | required | the model that advises, a stronger one than the agent's own |
| `advisor.most` | whole number | `3` | how often the agent may ask it for one question |
| `advisor.before_answer` | true · false | `true` | have it look at the first draft of an answer that took tools, when the agent didn't ask it: weaker models seldom do by themselves |
| `advisor.effort` | `low` · `medium` · `high` |  | how hard it thinks (default: as its own settings say) |
| `knowledge` | list of text |  | collections it may search |
| `research` | settings |  | the tool `research`: code searches and reads for many questions at once, over several rounds, and brings back statements with the passages they stand in; `true` or with settings (default: none) |
| `research.web` | true · false | `true` | searches the web and reads pages, with what `web:` sets up |
| `research.watched` | true · false · `needed` | `false` | the pages are opened in the browser of the person's computer (`computer:`), one after the other, where the person can watch; at a check for persons they are asked to get through it, for three minutes at most. `needed`: only those that a plain reader is refused, or that show it no text |
| `research.knowledge` | list of text |  | collections of documents that are searched too |
| `research.member` | text |  | a member that looks into each question as well, with tools of its own: for a database, or a service |
| `research.ask` | `plan` · `never` | `plan` | `plan`: the person sees the questions first and may change them; where nobody can be asked it goes ahead |
| `research.rounds` | whole number | `3` | how often what is still open is looked into |
| `research.questions` | whole number | `16` | questions looked into in all, over all rounds |
| `research.pages` | whole number | `30` | pages read in all, also where `web.fetch.max_pages` is less |
| `research.then` | list of text |  | the tools the agent may use in one round after the findings, before it writes; [] for none (default: all, as often as it likes) |
| `research.seconds` | number |  | the most a research may take, its answer included: then the next draft goes out with what holds |
| `research.reach` | text |  | what the places to look in don't have, in a sentence: the agent knows it before it begins |
| `research.model` | text |  | the model that reads the sources and finds what is still open (default: the default one) |
| `memory` | list of text |  | kinds of memory it uses (default: every kind there is, for an agent people talk to) |
| `guarantees` | settings |  | what its model sees of the data |
| `guarantees.data_to_model` | `summary` · `rows` | `summary` | `summary`: the model sees what a large result holds and cites it by reference; `rows`: it sees every row |
| `limits` | settings |  | what one run may use |
| `limits.tool_calls` | whole number | `60` | tool calls the agent may make for one request; then it answers with what it has |
| `limits.model_calls` | whole number | `40` | the same for its model calls |
| `limits.wall_seconds` | number | `900` | seconds a question may take, the whole team's work together; then it answers with what it has |
| `limits.cost` | number |  | what the model calls of a question may cost, the whole team's together, in the project's currency (each model needs its `price`); then the person is asked whether to go on |
| `limits.tokens` | whole number |  | the same limit in tokens, those read and those written together |
| `limits.tools` | map |  | calls of single tools for one request, `{web_search: 6}`; several names, separated by commas, share one limit. More are not made, and the agent works with what it holds |
| `role` | `assistant` |  | `assistant`: the one agent that each person has for everything. It has one lasting chat with each (`GET /assistant`), and hands longer work on where `channels.long_work` says so |
| `directs` | list of text |  | agents it may give a piece of work in a chat of its own, with the tool `open_thread`; `own`: also those the person made (default: itself) |
| `hands_on_to` | list of text |  | agents it may give a person's question to, as it stands, who then answer it in the same chat in its place (tool `hand_on`, there by itself) |
| `ask_user` | true · false |  | may it stop to ask the person (default: orchestrators may) |
| `approval` | list of text |  | tools that wait for the person's approval |
| `labels` | map |  | names shown to people: `name` for the agent, a tool's name for a tool |
| `as_tool` | settings |  | its name and answer when it is given to other code as a tool |
| `as_tool.name` | text | required | the tool's name |
| `as_tool.returns` | `text` · `report` | `text` | the words alone, or the whole report as JSON |
| `as_tool.description` | text |  | what it is for (default: the agent's own) |
| `middleware` | list of any |  | LangChain middleware: import paths, each optionally with arguments |
| `context` | map |  | this agent's own `context:` settings |
| `definitions` | list of text |  | headings of the pack's definitions.md its prompt carries |
| `lessons` | list of text |  | short lines on how to work, learned from answers that were wrong (`keystone improve` writes them) |

## agents: worker

What a `kind: worker` agent has besides.

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `kind` | `worker` | `worker` | does the work with its tools |
| `report` | settings |  | what it hands back and how that is checked |
| `report.schema` | any | `keystone.Report` | the report's model: `keystone.Report`, your own as pkg.mod:Class, or `text` for plain text |
| `report.checks` | map | `{"references": "send_back", "figures": "send_back", "names": "send_back", "counts": "send_back", "caveats": "send_back", "claims": "send_back", "comparisons": "send_back", "addresses": "send_back", "done": "send_back"}` | as for an answer |
| `report.attempts` | whole number | `2` | as for an answer |
| `report.refused` | `mark` · `leave_out` | `mark` | as for an answer |
| `report.rubric` | settings |  | as for an answer |
| `report.rubric.criteria` | list of text · `{impl: pkg.mod:obj}` | required | one thing each, in plain words (`It says when the loan ends.`); also a rubric of keystone's by its name, your own as a markdown file, or a judge of your own as `{impl: pkg.mod:Judge}` |
| `report.rubric.model` | text |  | the model that grades (default: the default model) |
| `report.rubric.most` | whole number | `2` | how often what is not met goes back before the answer goes out with it written under it |
| `report.sources` | settings |  | as for an answer |
| `report.sources.model` | text |  | the model that compares (default: the default model) |
| `report.sources.most` | whole number | `2` | how often a statement that its source doesn't make goes back before the answer goes out with that under it |
| `handoff` | true · false | `true` | may it pass the question to another member |

## agents: orchestrator

What a `kind: orchestrator` agent has besides.

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `kind` | `orchestrator` | `orchestrator` | gives work to its members and writes the answer |
| `members` | list of any |  | names of agents, or `{agent, call_prefix, max_parallel}` |
| `planning` | `off` · `auto` · `always` | `auto` | `off`, `auto` (it decides) or `always` |
| `plan` | settings |  | how it plans |
| `plan.max_plans` | whole number | `3` | plans one question may make, the first included |
| `router` | settings |  | a fast way to the one member a first question is plainly for |
| `router.model` | text |  | the model that picks the member (default: the agent's own) |
| `answer` | settings |  | what it answers and how that is checked |
| `answer.schema` | any | `keystone.Answer` | the answer's model: `keystone.Answer`, your own as pkg.mod:Class, or `text` for plain text |
| `answer.parts` | list of `points` · `sections` · `key_figures` · `compared` · `tables` · `next_steps` · `scope` | `["compared", "tables"]` | what an answer may hold besides its summary; `[]` for the summary alone, `null` for every part. What the reader has to know, the caveats and what was not covered, always stays |
| `answer.checks` | map | `{"references": "send_back", "figures": "send_back", "names": "send_back", "counts": "send_back", "caveats": "send_back", "claims": "send_back", "comparisons": "send_back", "addresses": "send_back", "reconcile": "send_back", "rescoped": "send_back", "done": "send_back", "dates": "log", "plan": "send_back", "length": "log"}` | each check's mode: `send_back`, `log` or `off`; a list means those checks send back |
| `answer.attempts` | whole number | `2` | how often an answer is sent back before it goes out with what is wrong written under it |
| `answer.refused` | `mark` · `leave_out` | `mark` | what becomes of what is still refused after that: `mark` writes under the answer what is not certain, `leave_out` takes those sentences out, and the answer says how many went |
| `answer.max_chars` | whole number | `6000` | the longest answer the `length` check lets pass; null: any |
| `answer.rubric` | settings |  | what a good answer has, graded by another model; a list means those criteria |
| `answer.rubric.criteria` | list of text · `{impl: pkg.mod:obj}` | required | one thing each, in plain words (`It says when the loan ends.`); also a rubric of keystone's by its name, your own as a markdown file, or a judge of your own as `{impl: pkg.mod:Judge}` |
| `answer.rubric.model` | text |  | the model that grades (default: the default model) |
| `answer.rubric.most` | whole number | `2` | how often what is not met goes back before the answer goes out with it written under it |
| `answer.sources` | settings |  | each statement that cites a page or a document is compared with what stands there; `true` for its defaults |
| `answer.sources.model` | text |  | the model that compares (default: the default model) |
| `answer.sources.most` | whole number | `2` | how often a statement that its source doesn't make goes back before the answer goes out with that under it |
| `together` | settings |  | how its members work with each other and are asked again: `ask_again`, `notes`, `board` (default: none) |
| `together.ask_again` | settings |  | the tool `ask_again`: a follow-up to a member that still has what it read and reported. Costs the lead one tool to read, and nothing more until it is used; then the member's earlier messages are sent again |
| `together.ask_again.rounds` | whole number | `3` | follow-ups one call may get in one question |
| `together.ask_again.within` | `question` · `chat` | `question` | `question`: until the answer is given; `chat`: in the chat's next questions too |
| `together.ask_again.keep` | whole number | `8` | with `within: chat`, how many calls stay to be asked, the latest first |
| `together.notes` | settings |  | the tools `tell_member` and `ask_member`: members that work beside each other pass on findings and ask. Costs every member two tools to read, and a model call for each note it writes |
| `together.notes.most` | whole number | `4` | notes and questions one call may send |
| `together.notes.chars` | whole number | `600` | the longest one |
| `together.notes.wait_seconds` | number | `60` | how long a question waits for its answer; 0: never |
| `together.board` | settings |  | every piece of the team's work, sent to clients as it moves and shown to each member that begins, with the tool `suggest_step`. Costs every member one tool and a line for each piece to read |
| `together.board.suggestions` | whole number | `2` | further pieces of work one member call may suggest |
| `workflow` | settings |  | the tool `run_phases`: the same work for each of many things, written down in phases and run by code; `true` or with settings (default: none) |
| `workflow.pieces` | whole number | `100` | pieces of work one question may take this way |
| `workflow.ask_above` | whole number | `20` | with more pieces than this, the person is asked first; where nobody can be asked, no more than this are run. null: never ask |
| `max_depth` | whole number | `4` | levels its team may nest |
| `max_parallel` | whole number | `4` | members at work at once |

## agents: remote

What a `kind: remote` agent has besides.

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `kind` | `remote` | `remote` | an agent elsewhere, reached over A2A |
| `a2a` | settings | required | where it is |
| `a2a.url` | text | required | the remote agent's address, the one its card is under |
| `a2a.card` | text |  | where its card is, when that is not `<url>/.well-known/agent-card.json` |
| `a2a.auth` | `none` · `principal` · `service` | `none` | who asks it: nobody it knows, the person (their own token is passed on), or this app (`service:<secret>`) |
| `a2a.key` | secret text |  | the secret of `auth: service`, sent as a bearer token |
| `a2a.headers` | map |  | more headers it wants with each request, such as the key it knows this app by |
| `a2a.trace` | true · false |  | send the running trace's id (W3C `traceparent`) with each request, so that its work is seen in the same trace (default: to one that is asked as the person) |
| `a2a.timeout` | number | `600` | seconds one request to it may take, all its work included |
| `a2a.stream` | true · false | `true` | read its work as it goes, when it can |
| `a2a.http` | any |  | your own httpx.AsyncClient, or what makes one, as pkg.mod:name: for a proxy, a client certificate, a test |

## agents: graph

What a `kind: graph` agent has besides.

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `kind` | `graph` | `graph` | any LangGraph graph |
| `graph` | any | required | a compiled graph or a function that makes one, as pkg.mod:name |
| `input` | map | `{"need": "messages"}` | which key of its state takes the question |
| `output` | map | `{"report": "messages"}` | which key of its state holds the result |

## a2a

Agents here that other agents may call over A2A, each as the person who asks.

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `serve` | settings by name |  | the agents other agents may call: names, or each name with its settings |
| `serve.<name>.path` | text |  | where it is served (default: /a2a/<agent>) |
| `serve.<name>.description` | text |  | what it is for, on the card (default: the agent's own) |
| `serve.<name>.skills` | list of settings |  | what is on the card (default: one skill, from the agent's description) |
| `serve.<name>.skills[].id` | text | required | a short name in one word |
| `serve.<name>.skills[].name` | text |  | its name for people (default: from the id) |
| `serve.<name>.skills[].description` | text |  | what to ask it for |
| `serve.<name>.skills[].examples` | list of text |  | requests it answers well |
| `serve.<name>.skills[].tags` | list of text |  | words to find it by |
| `serve.<name>.callers` | list of text |  | only these of `a2a.callers` (default: all of them) |
| `callers` | settings by name |  | the apps that may call, by name |
| `callers.<name>.key` | secret text | required | its key, from the environment: `env:NAME` |
| `callers.<name>.push_urls` | list of text |  | addresses it may have the end of a task sent to: each allows what is under it |
| `require_caller` | true · false | `true` | only known callers; off: any app that comes with a person's valid token |
| `url` | text |  | this server's address as callers reach it, for the card (default: the one the request came to) |
| `inline_file_bytes` | whole number | `1000000` | a file up to this size goes in the answer itself; a larger one as an address to fetch it from |
| `status_seconds` | number | `1` | least time between two lines on how the work goes |
| `push_networks` | list of text |  | networks of your own that `push_urls` may be in, as 10.0.0.0/8 (default: public addresses only) |

## artifacts

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `dir` | text | `var/artifacts` | folder for the files, relative to the project |
| `keep_days` | number | `30` | then they are removed; null: kept |
| `model` | text |  | the model that writes them (default: the agent's own) |
| `effort` | `low` · `medium` · `high` |  | how hard that model thinks; `low` is faster (default: as its own settings say) |
| `attempts` | whole number | `3` | how often a draft is sent back before it is given up |
| `checks` | map |  | checks each draft goes through besides ours, by name, such as one of your own: `send_back`, `log` or `off` |
| `guide` | text |  | what everyone who writes a file is told, whatever its kind: your house style |
| `max_rows` | whole number | `100000` | rows of one exported list |
| `theme` | settings |  | colours, fonts and paper |
| `theme.accent` | text | `#1757ac` | colour of headings and rules |
| `theme.palette` | list of text | `["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]` | colours of a chart's series, in order; neighbours must be told apart by colour-blind readers too |
| `theme.gain` | text | `#00805a` | colour of a chart's bars above zero, for columns that the pack's labels.yaml calls `signed` |
| `theme.loss` | text | `#cf3f4f` | and of those below zero |
| `theme.font` | text |  | a TrueType file for all text (default: one found on this machine that covers most scripts of Europe) |
| `theme.bold_font` | text |  | its bold cut |
| `theme.page` | `a4` · `letter` | `a4` | paper of reports |
| `brand` | settings |  | whose files they are |
| `brand.name` | text |  | shown at the top of reports and on the first slide |
| `brand.mark` | text |  | a PNG or JPEG shown beside the name |
| `brand.footer` | text |  | a line at the foot of each page |
| `browser` | `docker` · `{impl: pkg.mod:obj}` |  | where a small web app is opened and tried before it is handed over: `docker`, the image that `keystone computer build` makes, in a container of its own without a network; or `{impl: pkg.mod:Browser}` (default: nowhere) |
| `kinds` | settings by name |  | built-in kinds switched, and your own. `app`, small web apps, is off until it is named here |
| `kinds.<name>.import` | text |  | a kind of your own, as pkg.mod:Class |
| `kinds.<name>.enabled` | true · false | `true` | whether agents may make it |
| `kinds.<name>.description` | text |  | what agents read about it, in place of its own words |
| `kinds.<name>.config` | map |  | arguments for the kind, one of ours or your own |

## knowledge

By name.

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `<name>.about` | text | required | what is in it, as agents read it to choose where to search |
| `<name>.sources` | list of text |  | files and folders, relative to the project |
| `<name>.retriever` | `{impl: pkg.mod:obj}` |  | a LangChain retriever, or a function that makes one, as pkg.mod:name; in place of `sources` |
| `<name>.roles` | list of text |  | who may search it (default: everyone) |
| `<name>.embeddings` | text · `{impl: pkg.mod:obj}` |  | for search by meaning: one of your `models:`, or LangChain embeddings as {impl: pkg.mod:name}; none: by words alone |
| `<name>.meaning` | number | `0.6` | the weight of meaning when both are used; the rest is for words |
| `<name>.order` | settings |  | a second look at the best that was found |
| `<name>.order.model` | text |  | one of your `models:` |
| `<name>.order.by` | `asking` · `scoring` | `asking` | `asking`: a chat model reads the passages and names those that help, best first; `scoring`: a reranking model scores each, over the server's `/rerank` |
| `<name>.order.impl` | `{impl: pkg.mod:obj}` |  | your own: called with the question and the texts, gives their places, best first |
| `<name>.order.of` | whole number | `30` | how many passages it is given; under 30 it helps less |
| `<name>.show` | whole number | `6` | passages given to the agent |
| `<name>.show_chars` | whole number | `16000` | text shown at once; the rest stays held |
| `<name>.opens` | true · false | `true` | agents may read on in a document they found (`read_document`): around a passage, or some pages |
| `<name>.dir` | text | `var/knowledge` | folder for the index, relative to the project |

## models

By name. One named model. `provider` is any `init_chat_model` provider (openai, anthropic, ollama, …); an OpenAI-compatible server (vLLM, llama.cpp, LM Studio) is `provider: openai` with its `base_url`.

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `<name>.provider` | text | `openai` | any provider `init_chat_model` knows |
| `<name>.model` | text | required | the name the provider or server gives it |
| `<name>.base_url` | text |  | your own server's address |
| `<name>.api_key` | secret text |  | the key (use env:NAME, never the key) |
| `<name>.temperature` | number |  | default: the provider's |
| `<name>.max_tokens` | whole number |  | longest reply (default: the provider's) |
| `<name>.timeout` | number | `300` | seconds without any sign of the server before a call fails; a local model's reply may take longer as a whole |
| `<name>.stall` | number | `300` | seconds a reply that has begun may say nothing before it is given up and asked again (local models) |
| `<name>.retries` | whole number | `2` | how often a call is asked again when the server can't be reached or is busy |
| `<name>.max_in_flight` | whole number | `48` | calls at once to this model's server; models on one server share its queue |
| `<name>.when_busy` | whole number | `16` | calls at once while the server is busy or doesn't say (a server of your own; others are never asked) |
| `<name>.beside_talk` | whole number |  | calls at once of all other work while somebody talks with an agent, so that they hear it soon (default: no limit of its own; what is spoken goes first in any case) |
| `<name>.busy_at` | whole number | `48` | requests running on the server, anyone's, from which it counts as busy |
| `<name>.load_label` | text |  | text that marks this model's lines in the server's `/metrics`, where one address serves several models |
| `<name>.reasoning` | `keep` · `drop` | `keep` | send the model its own reasoning again within a question, or drop it |
| `<name>.effort` | `low` · `medium` · `high` |  | how hard it thinks when the agent doesn't say |
| `<name>.effort_params` | map |  | what each effort adds to the request, for a server of your own; without it an effort changes nothing there, and short looks (`low`: the router, the order of what a search found) take as long as an answer |
| `<name>.context_tokens` | whole number · `auto` | `auto` | the window; `auto` asks the server |
| `<name>.adapter` | `auto` · `local` · `none` | `auto` | the adapter for local models; `auto`: for a server of your own |
| `<name>.priority` | `talking` · `interactive` · `thread` · `background` | `interactive` | its place in the queue |
| `<name>.price` | settings |  | what a million tokens cost; without it tokens are counted and no money is shown |
| `<name>.price.read` | number | required | a million tokens of what it is given |
| `<name>.price.cached` | number |  | of those, a million its cache held (default: as read) |
| `<name>.price.stored` | number |  | of those, a million written into its cache, where the provider bills that apart (default: as read) |
| `<name>.price.written` | number | required | a million tokens of what it writes, its reasoning among them |
| `<name>.cache` | `5m` · `1h` · `off` | `5m` | how long the provider keeps an agent's prompt between calls, where it keeps only what it is asked to (Claude): `5m`, `1h` (dearer to write; for teams whose lead waits longer than that) or `off` |
| `<name>.params` | map |  | more arguments for the LangChain model |

## mcp

By name.

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `<name>.url` | text |  | the server's address; or name a `command` |
| `<name>.command` | text |  | a program to start instead, which is spoken to over its input and output. Each question has one of its own |
| `<name>.args` | list of text |  | what the program is started with |
| `<name>.env` | map |  | variables for the program. Of this server's own it gets only PATH, HOME and the like, so name here what it needs, as env:NAME |
| `<name>.cwd` | path |  | the folder the program runs in (default: the project's) |
| `<name>.transport` | `streamable_http` · `sse` | `streamable_http` | how it is spoken to |
| `<name>.trusted` | true · false | `false` | your own server: believe what it says about its tools, and what it returns is your own data |
| `<name>.reads` | list of text |  | tools that only read, so they run without approval (names or patterns such as get_*) |
| `<name>.person_token` | true · false |  | send the person's own token as `Authorization: Bearer` on each call (default: to trusted servers) |
| `<name>.trace` | true · false |  | send the running trace's id (W3C `traceparent`) with each call, so that what the server does is seen in the same trace (default: to trusted servers) |
| `<name>.partition` | text |  | the tenant, region or store these calls are fixed to |
| `<name>.headers` | map |  | sent with every request |
| `<name>.sign_in` | settings |  | each person uses the server with an account of their own, which they connect in your app |
| `<name>.sign_in.client_id` | text |  | this app as you registered it with the server's sign-in service; or the https address of a page of yours that describes the app (a client ID metadata document). Default: the app registers itself, where that is allowed |
| `<name>.sign_in.client_secret` | secret text |  | its secret, if it got one: env:NAME |
| `<name>.sign_in.client_name` | text | `keystone` | what people read on the sign-in page, when the app registers itself |
| `<name>.sign_in.scopes` | list of text |  | the rights to ask for (default: those the server names) |
| `<name>.sign_in.issuer` | text |  | the address of the only sign-in service to accept; needed for one on a private network (default: the one the server names) |
| `<name>.timeout` | number | `30` | seconds for one call, and for a program to start |
| `<name>.whole_lists` | true · false | `true` | read a list that comes in pages to its end, when the tool says how it pages (servers made with keystone do) |
| `<name>.max_rows` | whole number | `10000` | the most rows one such list is read to |
| `<name>.once` | true · false | `true` | make the same read once per question, whoever in the team asks (for trusted servers that describe their tools) |
| `<name>.keep` | settings |  | keep reads between questions until the data changes (for trusted servers that describe their tools) |
| `<name>.keep.changes_with` | text | required | the tool whose answer changes when the data does (its load times, a version); asked once per question |
| `<name>.keep.fields` | list of text |  | which fields of that answer count (default: all of it, so leave out what changes at every call) |
| `<name>.keep.tools` | list of text | `["*"]` | names or patterns of the tools to keep: only those over loaded data, none over what people change during the day |
| `<name>.keep.shared` | true · false | `false` | people with the same scopes and roles get each other's reads; only when the server shows such people the same rows |
| `<name>.keep.dir` | text | `var/reads` | folder for them, relative to the project |
| `<name>.keep.max_mb` | number | `500` | the least recently used go first |
| `<name>.keep.days` | number | `7` | one not used for this long goes |
| `<name>.keep.wait_s` | number | `60` | how long to wait for another question reading the same |
| `<name>.max_parallel` | whole number | `8` | calls under way at the server at once |

## evals

Evals: `keystone eval` runs cases against the project's agents.

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `judge` | settings |  | who grades what code can't |
| `judge.model` | text |  | one of `models:` (default: the default model) |
| `judge.impl` | `{impl: pkg.mod:obj}` |  | your own: `{impl: pkg.mod:Name, config: {}}` |
| `user` | settings |  | who plays the person in cases with `user:` |
| `user.model` | text |  | one of `models:` (default: the default model) |
| `user.impl` | `{impl: pkg.mod:obj}` |  | your own: `{impl: pkg.mod:Name, config: {}}` |
| `results` | text | `evals/results` | the folder that results are kept in |
| `labels` | text |  | a file of answers that people graded, which the judge is compared with |
| `parallel` | whole number | `3` | runs at once |
| `timeout` | number | `600` | seconds one question may take; longer is a failed run |
| `again` | whole number | `2` | how often a run is tried again that says nothing about the agent: the model server didn't answer, or the data changed meanwhile |

## files

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `dir` | text | `var/files` | folder for attached files, relative to the project |
| `max_bytes` | whole number | `25000000` | size of one file |
| `max_files` | whole number | `20` | files in one chat |
| `max_total_bytes` | whole number | `1000000000` | size of all files one person keeps |
| `keep_days` | number |  | then they are removed; null: kept |
| `show_chars` | whole number | `12000` | text shown at once; the rest stays held |
| `read` | settings |  | what reading one file may cost |
| `read.max_pages` | whole number | `300` | pages or slides read; the rest is named as left out |
| `read.max_rows` | whole number | `50000` | rows kept of each table; a cut table says so |
| `read.max_cells` | whole number | `1000000` | cells kept of all tables of one file together |
| `read.max_tables` | whole number | `50` | tables read of one file |
| `read.max_unpacked_bytes` | whole number | `300000000` | size of an Office file once unpacked |
| `read.seconds` | number | `60` | time for one file |
| `read.memory_mb` | whole number | `2048` | memory for one file |
| `pictures` | settings |  | pages that are pictures |
| `pictures.model` | text |  | the named model that looks at them; none: the default one |
| `pictures.max_pages` | whole number | `40` | pages of one file looked at; 0: none |
| `pictures.seconds` | number | `240` | no page is started after this |
| `pictures.parallel` | whole number | `4` | pages looked at at once |
| `pictures.dpi` | whole number | `150` | how finely a page is drawn |

## folder

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `dir` | text | `var/folders` | where the folders are kept, relative to the project |
| `max_bytes` | whole number | `25000000` | size of one file |
| `max_files` | whole number | `500` | files one person may have |
| `max_total_bytes` | whole number | `500000000` | size of all files of one person |
| `show_chars` | whole number | `12000` | text of a file an agent sees at once; the rest is held |
| `read` | settings |  | what reading one file may cost |
| `read.max_pages` | whole number | `300` | pages or slides read; the rest is named as left out |
| `read.max_rows` | whole number | `50000` | rows kept of each table; a cut table says so |
| `read.max_cells` | whole number | `1000000` | cells kept of all tables of one file together |
| `read.max_tables` | whole number | `50` | tables read of one file |
| `read.max_unpacked_bytes` | whole number | `300000000` | size of an Office file once unpacked |
| `read.seconds` | number | `60` | time for one file |
| `read.memory_mb` | whole number | `2048` | memory for one file |

## improve

How agents learn from their mistakes: `keystone improve`.

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `writer` | settings |  | who writes the lessons; take the strongest model you have |
| `writer.model` | text |  | one of `models:` (default: the default model) |
| `writer.impl` | `{impl: pkg.mod:obj}` |  | your own: `{impl: pkg.mod:Name, config: {}}` |
| `tries` | whole number | `6` | how many lessons are tried in one go; one that may not be a lesson is written again and doesn't count |
| `runs` | whole number | `3` | runs of each case, with the lessons and without, that decide |
| `try_runs` | whole number | `2` | runs of each case while trying |

## binders

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `most` | whole number | `50` | binders a person may have |
| `instructions_chars` | whole number | `4000` | how long the instructions of one may be; agents read them with every question |
| `dir` | text | `var/binders` | folder for the files in binders, relative to the project |
| `max_files` | whole number | `50` | files in one binder; how large they may be is said under `files` |
| `memory` | `own` · `shared` | `own` | what is remembered of the chats in a binder: kept for that binder alone (`own`), or with what is remembered of all others (`shared`) |

## brief

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `at` | any | `"08:00:00"` | when it comes, for who names no time of their own |
| `every` | `day` · `workday` | `day` | the days, for who names none |
| `sections` | list of text |  | what is in it, in this order: `waiting`, `due`, `calendar`, `happened`, `standing` and those of `own` (default: all) |
| `own` | settings by name |  | sections of the project's own, by name |
| `own.<name>.title` | text | required | as the person reads it |
| `own.<name>.ask` | text |  | a question that an agent answers for the person, checked like any answer. It costs a run for each brief |
| `own.<name>.agent` | text |  | with `ask`: which agent (default: the entry agent) |
| `own.<name>.only_changed` | true · false | `false` | with `ask`: left out while nothing its answer rests on is another than in the last brief that had it |
| `own.<name>.code` | `{impl: pkg.mod:obj}` |  | `{impl: pkg.mod:make}`: `make()` gives a function (person, look) -> a text, a list of lines, or None when there is nothing to say; `look` has `since`, `now`, `zone`, `names` and `preferences`, what the person set |
| `titles` | map |  | other titles for keystone's own sections |
| `lines` | whole number | `8` | lines in one section; the rest is counted |
| `seconds` | number | `120` | how long one section may take; one that takes longer is named and left out |

## channels

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `open_threads` | `allow` · `ask` · `never` | `allow` | whether an agent with the tool `open_thread` may start work in a chat of its own: by itself, after the person's yes, or not |
| `open_channels` | `allow` · `ask` · `never` | `ask` | the same for new channels, with the tool `open_channel` |
| `threads_per_question` | whole number | `5` | chats one question may open |
| `tell_when_done` | true · false | `false` | the person is told when work that an agent gave away has ended: a standing agent that code sets up reads the result and says what came of it. The agent that gives work away needs the tool `work_status` |
| `long_work` | `here` · `send_on` | `here` | `send_on`: an agent with `role: assistant` and the tool `open_thread` gives longer work a chat of its own. The first tools it calls for such a question are not run, nor those that take long by nature, and it is told to open one. What asks for longer work in other languages than English stands in the pack's words.yaml |
| `most` | whole number | `50` | open channels a person may have |

## chat_apps

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `apps` | settings by name |  | the chat apps people may write from, by name |
| `apps.<name>.kind` | text · `{impl: pkg.mod:obj}` |  | `telegram`, a kind you registered, or `{impl: pkg.mod:Class}` (default: the name it stands under) |
| `apps.<name>.token` | secret text |  | the bot's token (empty: this app is off) |
| `apps.<name>.webhook` | text |  | this server's public https address, for the app to send messages to; without it the server fetches them |
| `apps.<name>.api_url` | text |  | another server of the app's API |
| `apps.<name>.agent` | text |  | the agent that answers there (default: the first one served) |
| `code_minutes` | number | `10` | how long a code to link an account holds |
| `wrong_codes` | whole number | `5` | wrong codes an account may send in an hour |
| `approvals` | true · false | `true` | whether a person may approve an action in the chat app; false: they are sent to where they are signed in |
| `show_heard` | true · false | `true` | write back what was heard of a voice message |
| `speak` | true · false | `true` | answer a voice message with one too, beside the text, where `voice.tts` is set |
| `words` | settings |  | what the bot says by itself, in your words |
| `words.hello` | text | `I don't know whose account this is. Get a code where you are signed in, under chat apps, and send it to me.` | an account that isn't linked writes |
| `words.confirm` | text | `This links your account {account} here to {person}. Your messages are then answered as theirs, with what they may see. Go on only if you asked for this code yourself just now.` | a code arrives, before anything is linked |
| `words.link` | text | `Link` | the button that links |
| `words.leave_it` | text | `Leave it` | the button that doesn't |
| `words.left` | text | `Nothing was linked.` | they chose not to link |
| `words.linked` | text | `Linked to {person}. Ask me anything. /new starts a new chat, /help says what else there is.` | the account is linked |
| `words.wrong_code` | text | `This code doesn't hold. Codes work once and for a few minutes: get a new one.` | a code is unknown, used or too old |
| `words.too_many` | text | `Too many wrong codes. Try again in an hour.` | an account sent `wrong_codes` in an hour |
| `words.unlinked` | text | `This account is no longer linked. Your chats stay where you are signed in.` | the link has ended |
| `words.help` | text | `/new starts a new chat /stop stops what I work on /unlink ends the link to your account Write while I work, and I take it into account. You can send files and voice messages too.` | `/help`, or nothing to work on |
| `words.new` | text | `A new chat. What is it about?` | `/new` |
| `words.stopped` | text | `Stopped.` | `/stop` stopped something |
| `words.nothing_runs` | text | `Nothing is being worked on.` | `/stop` found nothing to stop |
| `words.signed_out` | text | `You need to sign in again: do so in your browser, get a new code there, and send it to me.` | the sign-in doesn't know the person any more |
| `words.private_only` | text | `I answer in private chats only.` | the bot was added to a group, which it leaves |
| `words.noted` | text | `Noted, I take it into account.` | a message reached the agent while it works |
| `words.busy` | text | `I am still working. Send it again when I am done, or stop me with /stop.` | a message could not reach the agent while it works |
| `words.unread` | text | `I had not read this yet: {text} Send it again if it still matters.` | a run failed before a message was read |
| `words.approve` | text | `Approve` | the button that approves an action |
| `words.refuse` | text | `Refuse` | the button that refuses it |
| `words.approve_all` | text | `Approve all {count}` | the same for several actions at once |
| `words.refuse_all` | text | `Refuse all` | the same for several |
| `words.approved` | text | `Approved` | after the button |
| `words.refused` | text | `Refused` | after the button |
| `words.waits_for_yes` | text | `This waits for you. Only the button approves it; what you write refuses it and says why.` | under an action that waits for approval |
| `words.waits_elsewhere` | text | `Something waits for your approval. Look at it where you are signed in.` | an action waits and `approvals` is false |
| `words.secret` | text | `{site} asks for something only you may type, such as a password. Never write it here, I could read it. Type it where you are signed in, then press the button.` | the computer's browser needs a password or a code, which is never taken here |
| `words.answered_already` | text | `That was answered already.` | a button of something that no longer waits |
| `words.no_model` | text | `I can't answer right now. Try again shortly.` | the agent's models are all down |
| `words.failed` | text | `That didn't work: {reason}` | something went wrong |
| `words.unexpected` | text | `the server's log says why` | the reason, where only the log has it |
| `words.not_heard` | text | `I heard nobody speak. Try again, or write it.` | a voice message without speech |
| `words.no_voice` | text | `I can't listen to voice messages here. Write it, please.` | a voice message, where `voice.stt` isn't set |
| `words.heard` | text | `I heard: {text}` | what a voice message said (`show_heard`) |
| `words.no_files` | text | `I can't read files here.` | a file, where the agent reads none |
| `words.attached` | text | `I attached {names}.` | files without a word: what the person is taken to have said |
| `words.file_there` | text | `{title} is too large to send here. You find it in this chat where you are signed in.` | a file that is too large for the app |

## notes

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `most` | whole number | `500` | notes a person may have |
| `chars` | whole number | `20000` | how long one may be; a longer one is refused, never cut |
| `hits` | whole number | `5` | notes an agent is shown at once, those that fit best |

## notices

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `deliver` | `{impl: pkg.mod:obj}` |  | `{impl: pkg.mod:make}`: `make()` gives what is called with each notice and its person: send push or mail from there. The notice is listed either way, and a person who set `notify` gets what they set |
| `keep_days` | whole number | `90` | how long a notice is kept |
| `remind` | settings |  | remind who can decide on a request that waits; `{}` switches it on (default: nobody is reminded) |
| `remind.after_days` | whole number | `2` | days after it was sent until the first one; a kind may have its own (`remind_after_days` in requests.yaml) |
| `remind.every_days` | whole number | `2` | days between one and the next about the same request |
| `remind.most` | whole number | `3` | how many a person gets about one request |
| `remind.at` | any | `"09:00:00"` | when they come, on the person's own clock: one message for all |
| `remind.every` | `day` · `workday` | `workday` | the days they come on |
| `breaks_through` | list of text | `["brief"]` | what is sent at once in a person's quiet hours too, by `kind` or `kind.what`, as `[brief, standing.trouble]` (default: the brief, whose time they chose themselves). What else happens then is sent together when they end (`preferences.quiet_hours`) |

## own_agents

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `entry` | text |  | the agent of the project that stands for all that people make: theirs have some of its tools and all of its checks (default: the first entry agent) |
| `make` | `allow` · `ask` · `never` | `ask` | agents with the tool `make_agent`: `ask`: the person sees the new agent and says yes; `allow`: it is made at once, also when the agent finds by itself that a job deserves one, unless it works at set times and `standing.from_chat` asks for those; `never`: only people make agents |
| `messages` | whole number | `12` | with the tool `message_agent`: how many messages one question, or one run of a job, may lead to among the agents, answers aside. 0: they don't write to each other |
| `most` | whole number | `10` | agents a person may make |
| `instructions_chars` | whole number | `4000` | how long the instructions of one may be |
| `ready` | list of settings |  | agents that people can start from |
| `ready[].name` | text | required |  |
| `ready[].does` | text | required | what it is for, in a sentence |
| `ready[].label` | text |  | its trade in a word or two, for a list of them |
| `ready[].instructions` | text |  | how it goes about its work |
| `ready[].tools` | list of text |  | which of the entry agent's tools it has |
| `ready[].depth` | text |  | a step of `depth:` |
| `ready[].look` | text |  | how your app draws it |
| `ready[].when` | settings |  | when it works by itself, as `{every: day, at: "08:00"}`; without a time zone in the person's own |
| `ready[].when.every` | `day` · `workday` · `week` · `month` · `minutes` | required | `day`, `workday` (every day but the weekend), `week`, `month`, or `minutes` |
| `ready[].when.at` | any | `["08:00:00"]` | the times of the day, as 08:00 |
| `ready[].when.on` | any | `[]` | the days of a week |
| `ready[].when.day` | whole number · `last` |  | the day of a month, or `last`; a month without that day has it on its last |
| `ready[].when.minutes` | whole number |  | how many, for `minutes` |
| `ready[].when.timezone` | text | `UTC` |  |
| `ready[].goal` | text |  | with `when`: what it does each time (default: what `does` says) |
| `ready[].tell` | `changes` · `always` | `changes` | with `when`: whether it tells only what is new, or something each time |
| `team` | true · false | `false` | a person can do without agents of the project's team, and have them back: `DELETE` and `PUT /team/{id}` |
| `dir` | text | `var/own-agents` | folder for the files given to them, relative to the project |
| `max_files` | whole number | `50` | files that one may have; how large they may be is said under `files` |

## preferences

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `apply` | list of `language` · `timezone` · `currency` |  | what a person's settings change in their answers: `language` (what they are answered in), `timezone` (the times they are shown and their agents work by), `currency` (agents are told which one they think in; no amount is converted by itself). None: they are only kept for your app |
| `languages` | list of text |  | the languages offered, as `en` or `pt-BR`; empty: any |
| `quiet_hours` | text | `none` | when nothing is sent to those who set no hours of their own, as `22:00-07:00` on each one's own clock. What happens then is in the list of `notices:` at once, and is sent together when the hours end |
| `quiet_days` | list of `monday` · `tuesday` · `wednesday` · `thursday` · `friday` · `saturday` · `sunday` |  | days on which nothing is sent to those who set none of their own, as `[saturday, sunday]` |
| `fields` | settings by name |  | fields of your app's own, by name |
| `fields.<name>.type` | `text` · `number` · `yes_no` · `choice` · `choices` | `text` | what it holds: `choice` one of `options`, `choices` several |
| `fields.<name>.options` | list of text |  | what may be chosen |
| `fields.<name>.default` | any |  | what counts until the person sets it |
| `fields.<name>.about` | text |  | what it is for, as your app shows it |
| `fields.<name>.told` | true · false | `false` | whether agents are told of it with each question |
| `fields.<name>.most` | whole number | `1000` | characters a text may have |

## shares

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `open_to` | `signed_in` · `anyone` | `signed_in` | who can read a shared chat with its link: people signed in to the same workspace, or anyone who has it |
| `link` | text |  | the page of your app that shows a shared chat, such as `https://app.example/shared#{key}`: behind a `#` the key stays out of every server's log |
| `days` | whole number | `30` | how long a link works when its person doesn't say |
| `most_days` | whole number | `365` | the longest that a person may say |
| `most` | whole number | `100` | links a person may have |
| `dir` | text | `var/shares` | folder for shared copies of files, relative to the project |

## skills

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `most` | whole number | `50` | skills a person may have |
| `chars` | whole number | `6000` | how long one may be; a longer one is refused, never cut |
| `shown` | whole number | `20` | skills an agent is told of with a question, those that fit it best; it can still open the others by name |
| `model` | text |  | who writes one down from a chat (default: the default model) |

## todos

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `own_words` | true · false | `true` | what the person asks for in their own words goes on the list at once; false: every item an agent writes is a suggestion they accept first |
| `per_question` | whole number | `5` | items an agent may write down for one question |
| `most` | whole number | `200` | items a person may have that are neither done nor dropped |

## connectors

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `keys` | list of secret text |  | secrets of 32 characters or more (env:NAME) that seal what opens people's accounts: the first seals, the others still open. Needed with `storage:`; without one, connections last as long as the process |
| `providers` | map |  | the accounts people may connect, by a name of yours: `{kind: imap \| google \| microsoft \| caldav, …}` or `{impl: pkg.mod:Class, config: {…}}` |
| `redirect_url` | text |  | the page of your app a sign-in comes back to, as registered with the provider |
| `most` | whole number | `10` | accounts a person may connect |
| `send_from` | list of text | `["web", "chat"]` | the `channel` of a signed-in person that may connect and send; others may only look |
| `sending` | settings |  | what sending is held to |
| `sending.sends_per_hour` | whole number | `30` | mails and invitations a person may send in an hour |
| `sending.recipients_most` | whole number | `20` | people one draft may go to |
| `sending.files_mb` | number | `3` | megabytes the files of one mail may have together; Microsoft 365 takes about 2 this way, whatever is set here |
| `sending.allowed_domains` | list of text |  | domains that may be written to; none: all of them |
| `sending.draft_hours` | whole number | `72` | a draft older than this is looked over and saved again before it goes |
| `reading` | settings |  | what the agents' tools read at once |
| `reading.mails` | whole number | `10` | mails a search shows |
| `reading.events` | whole number | `50` | events a look at the calendar shows |
| `reading.days` | whole number | `31` | days one look at the calendar spans |
| `reading.body_chars` | whole number | `20000` | characters of a mail that are read |
| `sort_model` | text |  | the model that tells which new mail matters, where a standing agent was told what does (default: the project's first) |
| `hours` | settings |  | when to look for a time to meet |
| `hours.start` | any | `"09:00:00"` | the first time offered begins no earlier |
| `hours.end` | any | `"17:00:00"` | and ends no later |
| `hours.weekends` | true · false | `false` | look on the days of the weekend too |
| `hours.step_minutes` | whole number | `30` | times begin on this grid |
| `hours.lead_minutes` | whole number | `60` | no time sooner than this from now |

## computer

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `machine` | `docker` · `ssh` · `ready` · `{impl: pkg.mod:obj}` | `docker` | `docker`: a container of its own for each person, which we start; `ssh`: servers you give; `ready`: containers you start with compose, which we give to one person after another, so that this service needs no rights on Docker; or your own `Machine` |
| `docker` | settings |  | how the container is run |
| `docker.binary` | text | `docker` | `docker`, or `podman` |
| `docker.runtime` | text |  | `runsc` (gVisor) puts a second kernel between the code and the host: use it when people outside your team can reach the agent |
| `docker.image` | text | `keystone-computer:2` | made by `keystone computer build`, or your own made from it |
| `docker.cpus` | number | `2` | processor cores |
| `docker.memory_mb` | whole number | `4096` | memory; a browser needs one or two thousand |
| `docker.processes` | whole number | `1024` | processes and threads |
| `ssh` | settings |  | the servers you give |
| `ssh.servers` | list of text |  | `host`, `host:port`, or a name from ~/.ssh/config. Each becomes the computer of one person, and stays it |
| `ssh.shared` | true · false | `false` | everybody works on the first server together, with the same files and sign-ins: for one person, or a team |
| `ssh.user` | text | `keystone` | the account that commands run as |
| `ssh.browser_user` | text | `keystone-browser` | the account that has the browser and the screen. The same one as `user` lets commands read the sign-ins |
| `ssh.key` | text |  | path of the private key (default: what `ssh` would use) |
| `ssh.known_hosts` | text |  | file with the servers' own keys (default: ~/.ssh/known_hosts). A server that is not in it is refused |
| `ssh.program` | text | `ssh` | the OpenSSH client |
| `ready` | settings |  | where those are that stand ready |
| `ready.folder` | text | `/run/computers` | where this service sees the folders it shares with them: one for each computer |
| `desktop` | true · false | `false` | the person finds a dock on the screen with the browser, the files and a terminal, also before an agent has opened anything |
| `per` | `person` · `chat` | `person` | `person`: one that stays, with its files and sign-ins, for all chats of a person; `chat`: a new one for each chat. Somebody who hasn't said who they are always gets one for the chat |
| `name` | text |  | what these computers are found by again (default: the project's folder). Give one if the project may move, as it does when each release has a folder of its own: else everybody starts with a new computer |
| `folder` | text | `var/computers` | where the way to the network of each container lies |
| `screen` | text | `1280x800` | width x height in pixels |
| `internet` | true · false | `true` | false: the computer reaches nothing |
| `sites` | list of text |  | the only sites it reaches, with their subdomains (default: any on the public internet) |
| `terminal_sites` | list of text |  | the only sites commands of the terminal reach, with their subdomains (default: none). A command can send whatever it likes there, and nobody sees it, so name no site that takes uploads from strangers. For `pip install`: pypi.org and files.pythonhosted.org |
| `allow_networks` | list of text |  | networks of your own it may reach too, such as 10.2.0.0/16; every other private address is refused |
| `act_on` | list of text |  | sites where agents type and click without asking the person first |
| `confirm` | `site` · `never` | `site` | `site`: the person is asked once per chat for each site before an agent types or clicks there |
| `always_ask` | list of text | `["buy", "pay", "order", "purchase", "checkout", "subscribe", "book", "send", "submit", "post", "publish", "delete", "remove", "confirm", "sign", "transfer"]` | words in the name of a button or link that wait for the person's yes each time, on every site; add those of the languages your people use |
| `captchas` | `person` · `ask` · `agent` | `person` | what asks for a human on a page: `person` does it, with the computer handed over; `ask`: the agent may try once the person says so; `agent`: it tries by itself, and hands over when it doesn't get through. Some sites forbid that and close accounts for it |
| `own_choices` | true · false | `false` | each person sets for their own agents who deals with captchas, on which more sites they may type and click without asking, and which sites they leave alone. It needs `preferences:`; `captchas` here is then what counts until they choose |
| `signs_in` | `form` · `person` · `never` | `form` | how a person gives a password or a code: `form`: they type it into your app, and it goes past the agent into the page; `person`: they take the computer in hand and type it into the page itself; `never`: what needs a sign-in is left alone, and nobody is asked for one |
| `pages` | whole number | `40` | addresses one question may open |
| `page_chars` | whole number | `16000` | of a page, what an agent sees at once |
| `command_s` | whole number | `300` | the longest a command of the terminal may take |
| `idle_minutes` | number | `30` | unused for so long, it is stopped; its files stay |
| `most` | whole number | `8` | computers running at once on this server |

## context

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `count_with_server` | true · false | `true` | count tokens with your own model server when it can |
| `approx_chars_per_token` | number | `2.5` | characters taken as one token when no server counts |
| `budget` | settings |  | room for a prompt, and what is cleared from it |
| `budget.enabled` | true · false | `true` | clear old results when a prompt fills up |
| `budget.reply_tokens` | whole number | `32768` | room kept for the reply; the prompt gets the rest |
| `budget.prompt_tokens` | whole number | `157286` | the most a prompt takes, however large the window: answers get worse as a prompt grows |
| `budget.low_water_share` | number | `0.6667` | one event clears down to this share of the room |
| `budget.room_share` | number | `0.5` | of the room above what can't be cleared, what an event leaves to the question's results at least |
| `budget.keep` | whole number |  | latest results never cleared (default: 2 for an orchestrator, 3 for a worker) |
| `budget.keep_reasoning` | whole number | `1` | latest messages whose reasoning is kept |
| `budget.exclude_tools` | list of text |  | tools whose results are never cleared (default: those that end or ask) |
| `budget.stub_text_chars` | whole number | `2000` | words kept of a cleared result |
| `budget.stub_figures_chars` | whole number | `4000` | figures kept of a cleared result, in characters |
| `budget.clear_inputs_over_chars` | whole number | `300` | a tool's argument longer than this goes with its result |
| `budget.reminder` | true · false |  | say what is still held once results were cleared (default: orchestrators) |
| `earlier` | settings |  | how earlier questions are carried |
| `earlier.enabled` | true · false | `true` | carry earlier questions as their answers, without the work |
| `earlier.share` | number | `0.12` | of the window, what all earlier questions take together |
| `earlier.figures` | whole number | `20` | the figures an answer gave that its record keeps as they read |
| `earlier.strip_reasoning` | true · false | `true` | leave out their reasoning |
| `earlier.keep_tools` | list of text | `["ask_user"]` | tools whose questions and replies are kept with the answer |
| `offload` | settings |  | large results set aside |
| `offload.enabled` | true · false | `true` | set a large result aside and show a preview; `read_back` opens it |
| `offload.over_tokens` | whole number |  | larger ones are set aside (default: 25000 for an orchestrator, 12000 for a worker) |
| `offload.list_rows` | whole number | `3` | rows of each list the preview shows |
| `offload.text_chars` | whole number | `400` | characters of each text it shows |
| `offload.depth` | whole number | `4` | levels it goes into |
| `offload.exclude_tools` | list of text | `["submit_answer", "submit_report", "edit_answer", "edit_report", "hand_off", "ask_user", "read_back", "delegate", "run_plan", "manage_work", "skill"]` | tools whose results are never set aside |
| `recall` | settings |  | earlier reads and answers brought back |
| `recall.enabled` | true · false | `true` | list what earlier questions read, and bring one back with `recall` |
| `recall.fresh_hours` | number | `24` | an earlier read older than this is read again, not reused |
| `recall.args_shown` | whole number | `3` | of a long list among a read's arguments, how many the index shows |
| `glossary` | settings |  | the pack's terms |
| `glossary.top_k` | whole number |  | glossary terms added to a question (default: 16 for an orchestrator, 12 for a worker) |
| `glossary.define_tool` | true · false | `true` | give agents the tool `define` |
| `summary` | settings |  | text summaries by Deep Agents |
| `summary.enabled` | true · false | `false` | write summaries |
| `summary.of` | `chat` · `question` | `chat` | `chat`: the whole chat, in place of the earlier questions keystone carries whole (`recall` still brings one back); `question`: the running question's work only, beside them |
| `summary.at_share` | number | `0.8` | of a prompt's room, how full it is when a summary is made |
| `summary.keep_share` | number | `0.2` | of a prompt's room, the latest messages kept as they are |
| `summary.model` | text |  | the model that writes it (default: the agent's own) |
| `summary.prompt` | text |  | its own instructions, with `{messages}` where the messages go |
| `small_list_rows` | whole number | `25` | a list of up to this many rows is shown whole |

## depth

By name. What is different for the agent that is asked and for its whole team.

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `<name>.effort` | `low` · `medium` · `high` |  | how hard their models think (default: as each agent says) |
| `<name>.limits` | settings |  | what one run of each may use; only what stands here changes |
| `<name>.limits.tool_calls` | whole number | `60` | tool calls the agent may make for one request; then it answers with what it has |
| `<name>.limits.model_calls` | whole number | `40` | the same for its model calls |
| `<name>.limits.wall_seconds` | number | `900` | seconds a question may take, the whole team's work together; then it answers with what it has |
| `<name>.limits.cost` | number |  | what the model calls of a question may cost, the whole team's together, in the project's currency (each model needs its `price`); then the person is asked whether to go on |
| `<name>.limits.tokens` | whole number |  | the same limit in tokens, those read and those written together |
| `<name>.limits.tools` | map |  | calls of single tools for one request, `{web_search: 6}`; several names, separated by commas, share one limit. More are not made, and the agent works with what it holds |
| `<name>.words` | text |  | told to them with the question: what to read besides, and what to look for. This changes an answer more than longer thinking does |

## memory

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `meanings` | settings |  | the person's own meaning of a word |
| `meanings.enabled` | true · false | `true` | false: this kind is neither kept nor read |
| `meanings.most` | whole number | `100` | meanings kept for one person |
| `meanings.shown` | whole number | `8` | meanings a question can bring along, those it touches first |
| `meanings.max_chars` | whole number | `400` | the longest meaning |
| `profile` | settings |  | who they are and how they work |
| `profile.enabled` | true · false | `true` | false: this kind is neither kept nor read |
| `profile.learn` | true · false | `true` | a model call after a chat learns from the person's own questions; false: only what they ask to be remembered |
| `profile.model` | text |  | the model that learns (default: `default_model`) |
| `profile.every` | whole number | `3` | questions gathered before it learns from them |
| `profile.after_hours` | number | `24` | or this long after it last did, when there is one |
| `profile.parts` | settings by name | `person, interests, habits, style, open` | what may be learned, by part |
| `profile.parts.<name>.about` | text | required | what belongs in it, as the model that learns reads it |
| `profile.parts.<name>.label` | text |  | its name as people read it (default: from its key) |
| `profile.parts.<name>.most` | whole number | `6` | lines it holds |
| `profile.parts.<name>.days` | whole number | `1` | on how many different days they must have asked about something before it is learned |
| `profile.most` | whole number | `30` | lines kept because the person asked |
| `profile.max_chars` | whole number | `300` | the longest line |
| `past_chats` | settings |  | their earlier questions |
| `past_chats.enabled` | true · false | `true` | false: this kind is neither kept nor read |
| `past_chats.embeddings` | text · `{impl: pkg.mod:obj}` |  | a model under `models:` that makes vectors, or your own LangChain Embeddings: search by meaning too (default: by words only) |
| `past_chats.meaning` | number | `0.6` | the weight of meaning against words |
| `past_chats.hits` | whole number | `10` | answers a search brings back |
| `past_chats.answer_chars` | whole number | `2000` | of each answer, what a search shows |
| `past_chats.keep_days` | whole number |  | days an answer is kept (default: until deleted) |
| `notebook` | settings |  | a notebook that each agent people talk to keeps of its own work, `{}` for the defaults (default: none) |
| `notebook.enabled` | true · false | `true` | false: this kind is neither kept nor read |
| `notebook.most` | whole number | `15` | lines one agent keeps for one person; it reads all of them always |
| `notebook.max_chars` | whole number | `240` | the longest line |
| `kinds` | map |  | kinds of your own by name: `{impl: pkg.mod:Kind, config: {...}}` |
| `never` | map |  | what is never remembered, whoever asks: a name for it, as the person reads it, and a regular expression that finds it (upper and lower case are the same): `{what you own: '\b(own\|hold)\b.*\bshares\b'}` |
| `confirm` | `ask` · `own_words` · `never` | `ask` | whether the person is asked before an agent keeps something: always (`ask`), only for what their own words don't say (`own_words`; a meaning is always asked about), or `never` |

## sandbox

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `backend` | `docker` · `{impl: pkg.mod:obj}` | `docker` | where sandboxes run |
| `docker` | settings |  | how Docker runs them |
| `docker.binary` | text | `docker` | `docker`, or `podman` |
| `docker.runtime` | text |  | `runsc` (gVisor) puts a second kernel between the code and the host: use it when people outside your team can reach the agent |
| `docker.host` | text |  | another machine's Docker, as `docker --host` takes it (`ssh://me@machine`, `tcp://machine:2376`); the images must be there. Default: ours |
| `places` | list of settings |  | several places instead of one: work goes to the one with most room, and to the others while one fails |
| `places[].name` | text | required | what it is called in events and in `keystone sandbox status` |
| `places[].backend` | `docker` · `{impl: pkg.mod:obj}` |  | default: `sandbox.backend` |
| `places[].docker` | settings |  | default: `sandbox.docker` |
| `places[].docker.binary` | text | `docker` | `docker`, or `podman` |
| `places[].docker.runtime` | text |  | `runsc` (gVisor) puts a second kernel between the code and the host: use it when people outside your team can reach the agent |
| `places[].docker.host` | text |  | another machine's Docker, as `docker --host` takes it (`ssh://me@machine`, `tcp://machine:2376`); the images must be there. Default: ours |
| `places[].max_running` | whole number |  | sandboxes at once of this server there (default: `sandbox.max_running`) |
| `ready` | whole number | `0` | sandboxes kept started for data tasks, so that none waits for one. Each is used once; they count in `max_running`, and each takes about 60 MB of memory while it waits |
| `images` | map | `{"code": "keystone-sandbox-code:1"}` | the image of each role |
| `profiles` | settings by name | `code` | what each role's sandbox may use |
| `profiles.<name>.cpus` | number | `2` | processor cores |
| `profiles.<name>.memory_mb` | whole number | `4096` | memory |
| `profiles.<name>.disk_mb` | whole number | `1024` | its working folder; held in memory, so part of memory_mb |
| `profiles.<name>.processes` | whole number | `512` | threads count too; the HiGHS solver starts one for every two cores of the machine |
| `profiles.<name>.timeout_s` | whole number | `1800` | a data task is told to hand in when three quarters of it are gone, and starts no step after nine tenths |
| `max_running` | whole number | `16` | sandboxes at once of this server |
| `keep_files` | true · false | `true` | keep a copy of the files an agent has in its sandbox (`filesystem: sandbox`), and put it into the next one when that one ends or fails |
| `keep_mb` | whole number | `50` | the largest copy kept of one chat's files, packed |
| `dir` | text | `var/sandboxes` | folder for those copies, relative to the project |
| `data_task` | settings |  | data tasks: a question answered by a program |
| `data_task.model` | text |  | the model that writes the code (default: the agent's own) |
| `data_task.force_tool` | true · false | `true` | make the model call the code tool in every reply; a model that refuses to be made to is only asked to |
| `data_task.max_steps` | whole number | `60` | a stop for a model that goes round in circles: a task takes a few, and its time (the profile's `timeout_s`) is what limits it |
| `data_task.step_s` | whole number | `120` | time for one step's code |
| `data_task.max_output_chars` | whole number | `8000` | what one step may print; more is refused |
| `data_task.max_pages` | whole number | `200` | pages of one list that `fetch` reads before it stops |
| `data_task.max_rows` | whole number | `20000` | rows a task may return |

## observability

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `service_name` | text | `keystone` | what traces and logs call this app |
| `environment` | text |  | `production`, `test`: said on each trace, log and score |
| `sample` | number | `1` | the share of runs that are traced |
| `ids` | `hashed` · `clear` | `hashed` | people and chats in traces and logs: a code that stays the same, or their ids as they are |
| `salt` | secret text |  | mixed into those codes, so that nobody can find a person by trying ids (env:NAME) |
| `content_chars` | whole number | `8000` | where content is sent: how much of one text |
| `traces` | settings |  | traces to an OpenTelemetry collector |
| `traces.endpoint` | text |  | the collector's address, `http://host:4318` (default: what the OTEL_EXPORTER_OTLP_* variables say) |
| `traces.headers` | map |  | sent along, a key for example |
| `traces.exporter` | `{impl: pkg.mod:obj}` |  | your own span exporter instead: `{impl: pkg:Exporter}` |
| `traces.timeout` | number |  | seconds for sending once, tries included (default: OTEL_EXPORTER_OTLP_TIMEOUT, else 10) |
| `traces.provider` | `own` · `app` | `own` | `app`: use the tracer provider your app has set up, and send where it sends |
| `traces.content` | true · false | `false` | send what was asked, read and answered too, not only names, times and counts |
| `langfuse` | settings |  | traces and scores to Langfuse |
| `langfuse.host` | text | required | its address, `http://localhost:3000` |
| `langfuse.public_key` | secret text | required | env:LANGFUSE_PUBLIC_KEY |
| `langfuse.secret_key` | secret text | required | env:LANGFUSE_SECRET_KEY |
| `langfuse.content` | true · false | `false` | send what was asked, read and answered, and the words beside a score |
| `langfuse.keep_days` | whole number |  | delete the traces of the keys' whole project there once they are older; with `environment`, those of it (default: they stay) |
| `langfuse.timeout` | number | `10` | seconds for one request |
| `metrics` | settings |  | `GET /metrics` for Prometheus |
| `metrics.token` | secret text |  | ask for it as a bearer token (default: anyone who reaches the address may read them) |
| `metrics.buckets` | list of number | `[0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 20, 30, 60, 120, 300, 600]` | the histograms' steps, in seconds |
| `metrics.most_values` | whole number | `100` | different values one label may have (tools, agents, workspaces); any more count as `other` |
| `logs` | settings |  | structured logs |
| `logs.format` | `json` · `text` | `json` | `text`: lines to read in a terminal |
| `logs.level` | `debug` · `info` · `warning` · `error` |  | what is written (default: KEYSTONE_LOG_LEVEL) |
| `logs.file` | text |  | write to this file, a new one each day (default: stderr) |
| `logs.keep_days` | whole number | `14` | days of log files that are kept |
| `feedback` | settings |  | thumbs, notes and problem reports on answers |
| `feedback.readers` | list of text |  | roles that may read reported and badly rated answers of everybody (none: nobody may) |
| `feedback.keep_days` | whole number | `90` | days an answer and its scores are kept |
| `feedback.tell_agents` | true · false | `false` | what a person writes against an answer goes along with their next question in that chat |
| `judges` | settings |  | models that grade a share of the runs |
| `judges.rules` | list of text · `{impl: pkg.mod:obj}` | required | built-in ones by name (faithful, answers, in_scope, satisfied), files of your own, or `{impl: pkg:Judge}` |
| `judges.sample` | number | `0.25` | the share of runs each rule grades |
| `judges.model` | text |  | the model that judges (default: the default model) |
| `judges.at_once` | whole number | `1` | runs graded at the same time |
| `judges.every_seconds` | number | `30` | how often finished runs are looked for |
| `judges.in_server` | true · false | `true` | the server grades beside its work; false: only `keystone judges` does, in a process of its own |
| `judges.evidence_chars` | whole number | `20000` | how much of what a run read is kept for its judges |
| `watchers` | list of `{impl: pkg.mod:obj}` |  | your own `Watcher`s: told of every run, agent, model call, tool call and check |

## requests

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `notify` | `{impl: pkg.mod:obj}` |  | `{impl: pkg.mod:make}`: `make()` gives what is called with a request and its newest step, after each step a person took: send mail from there |
| `directory` | `{impl: pkg.mod:obj}` |  | `{impl: pkg.mod:make}`: `make()` gives an async function (person, roles) -> the colleagues who hold one of these roles. The one a request is addressed to must then be among them |

## approvals

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `may_allow` | list of text |  | the tools a person may let agents use without asking each time (`send_note`, `calendar_*`). Asking about a tool, or ruling it out, is always theirs to choose |
| `from_chat` | true · false | `false` | a rule the person says in a chat ("never delete anything without asking", in English) counts there at once, and is offered to them as a standing rule. It can only make things stricter |
| `most` | whole number | `100` | rules a person may have |

## server

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `host` | text | `127.0.0.1` | address it listens on |
| `port` | whole number | `8000` | port it listens on |
| `agents` | list of text |  | agents served over AG-UI (default: the entry agents) |
| `auth` | `dev` · `{impl: pkg.mod:obj}` | `dev` | `dev` (who you say you are: never in production) or `{impl: pkg.mod:Provider}` |
| `cors_origins` | list of text |  | web origins that may call it from a browser; `*` is any, which then can't send the person's cookies |
| `feature_roles` | map |  | feature id → roles that may use it (any one is enough); unlisted: all |
| `agent_editors` | list of text |  | roles that may read, change and roll back agents while the server runs (none: nobody may) |
| `max_request_bytes` | whole number |  | size of one request (default: room for the largest file a chat may take) |
| `max_question_chars` | whole number | `20000` | length of one question; a longer one is refused, never cut |
| `title_model` | text |  | the model that names chats, from their first questions (default: the default model); `off`: a chat is called by its first question |
| `search_chats` | true · false | `false` | people can find their chats by what was said in them; questions and answers are kept once more for it |
| `routes` | list of text |  | routes of your own on this server: import paths of functions that take the app and the Keystone |
| `limits` | settings |  | what one person may ask of the server; with a database, of all servers together |
| `limits.requests_per_minute` | whole number |  | requests a person may send in a minute, all at once or spread (default: any number) |
| `limits.runs_at_once` | whole number |  | questions of one person that are worked on at the same time, in all their chats (default: any number) |
| `limits.kept_for_person` | whole number | `0` | of these, places that threads opened by an agent never take, so that the person can always ask (they wait for a place meanwhile) |
| `pages` | settings |  | how small web apps made in a chat are shown |
| `pages.url` | text |  | address of another host that leads to this server too, such as https://pages.example.org: small web apps are then shown there and nowhere else (default: this server's own) |
| `pages.framed_by` | list of text |  | web origins that may show them in a frame (default: this server's own and `server.cors_origins`; none of them: only a tab of their own shows them) |
| `pages.seconds` | number | `120` | how long the address of a page opens it; the app asks for a new one each time |
| `pages.key` | secret text |  | signs those addresses, as env:NAME: needed where several servers answer (default: made anew at each start) |
| `max_queued` | whole number | `20` | questions that may wait on one thread |
| `docs` | true · false | `true` | serve the API's own pages, /docs and /openapi.json |
| `keep_runs_seconds` | number | `600` | how long a finished run can be re-attached |
| `keepalive_seconds` | number | `15` | SSE keepalive comment when a run is quiet |
| `stop_seconds` | number | `30` | how long runs may still work once the server is told to stop; new ones are refused meanwhile |
| `take_over_seconds` | number | `30` | with a database: a server silent for so long counts as gone, and another one goes on with its runs |
| `interrupt_outcome` | true · false | `false` | end a paused run with AG-UI's structured interrupt outcome (clients that resume with `RunAgentInput.resume`); off, the pause is the `on_interrupt` event that older clients read |

## spending

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `per_day` | settings |  | what one person's questions may use on one day, on all servers together |
| `per_day.cost` | number |  | in the project's currency (each model needs its price) |
| `per_day.tokens` | whole number |  | those read and those written together |
| `at_day_limit` | `stop` · `ask` | `stop` | `stop`: the running question answers with what it has, and new ones are refused until the next day; `ask`: the person is asked whether to go on, for as much again, and may say yes as often as they like |
| `prices` | settings by name |  | prices of models that have none under `models:` (given in Python, for instance), by their name there or by the provider's own |
| `prices.<name>.read` | number | required | a million tokens of what it is given |
| `prices.<name>.cached` | number |  | of those, a million its cache held (default: as read) |
| `prices.<name>.stored` | number |  | of those, a million written into its cache, where the provider bills that apart (default: as read) |
| `prices.<name>.written` | number | required | a million tokens of what it writes, its reasoning among them |
| `currency` | text |  | what prices are in, `EUR` (default: the pack's currency) |
| `keep_days` | whole number | `90` | how long people's days are kept |

## standing

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `agents` | list of text |  | the agents that may work by themselves (default: the entry agents). An agent with a graph of its own or one elsewhere in its team can't be kept from acting, so it must be named here |
| `from_chat` | `allow` · `ask` · `never` | `ask` | what a person asks for in a chat (`propose_standing_agent`): `ask`: it waits for their yes; `allow`: it runs at once, and only what the agent thought of itself waits; `never`: agents set nothing up |
| `looks_around` | settings |  | the agent with `role: assistant` looks by itself for what its person should know: at their first visit, and then at these times. It tells only what is worth it, and changes nothing (default: it waits to be asked) |
| `looks_around.when` | settings |  | how often, as `{every: workday, at: "08:00"}`; in the person's own time zone where it is known |
| `looks_around.when.every` | `day` · `workday` · `week` · `month` · `minutes` | required | `day`, `workday` (every day but the weekend), `week`, `month`, or `minutes` |
| `looks_around.when.at` | any | `["08:00:00"]` | the times of the day, as 08:00 |
| `looks_around.when.on` | any | `[]` | the days of a week |
| `looks_around.when.day` | whole number · `last` |  | the day of a month, or `last`; a month without that day has it on its last |
| `looks_around.when.minutes` | whole number |  | how many, for `minutes` |
| `looks_around.when.timezone` | text | `UTC` |  |
| `looks_around.goal` | text |  | what it looks for (default: the one thing they may have missed) |
| `max_per_person` | whole number | `20` | standing agents a person may have |
| `max_running` | whole number | `4` | runs at once, over all servers |
| `min_minutes` | whole number | `15` | the shortest time between two looks |
| `moved_by` | number | `0` | the share a figure must have moved by to be told, `0.05` for 5% (default: any move) |
| `tries` | whole number | `3` | how often a run that fails is tried |
| `tell_failures_after` | whole number | `3` | looks and scheduled runs in a row that go wrong before their person is told |
| `run_minutes` | number | `30` | the longest one run may take |
| `answer_hours` | number | `72` | how long a run that asked its person waits for the answer (only those that may ask: `asks: true`) |
| `pause_unread` | whole number |  | pause a standing agent when its person has looked at none of the last so many pieces of news it told them (default: never) |
| `unread_days` | number | `5` | with `pause_unread`: only when they have looked at nothing it told for at least so many days, so that a busy weekend stops nothing |
| `keep_days` | whole number | `90` | how long runs, news and what is done are kept |
| `look_seconds` | number | `10` | how often the clock is looked at |
| `triggers` | map |  | triggers of your own: a name and the import path of a `keystone.standing.Trigger` |
| `feeds` | map |  | what people can follow all the time, by name: `{impl: pkg.mod:make}`, where `make()` gives a `keystone.standing.Feed`. With one there is the trigger `updates` |
| `most_a_day` | whole number | `8` | runs that `updates` starts for one standing agent in a day; what comes after that is told together later, and only what is pressing at once |
| `webhooks` | true · false | `false` | the trigger `webhook`: other systems wake a standing agent with a signed `POST /hooks/{id}` |
| `needs` | map |  | checks of your own for what a standing agent `needs` before it works, by name: `make()` gives `async (person, what) -> str \| None`, what is missing in words. `page` and `account` are there |
| `fewer` | true · false | `false` | `POST /standing/news/{id}/fewer`: a person says under a piece of news that they want fewer like it; its agent leaves such things out, and stays silent when nothing else is new |
| `try_run` | true · false | `false` | people can try a standing agent out: `POST /standing/{id}/try` lets it work once, notes what it would change or send instead of doing it, and says so |
| `notify` | `{impl: pkg.mod:obj}` |  | `{impl: pkg.mod:make}`: `make()` gives what is called with each piece of news and its standing agent: send mail or push from there. The news is listed either way |

## storage

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `url` | secret text |  | a Postgres database, `postgresql://user:password@host/name` (use env:NAME, never the password); without it, chats are kept in memory and end with the process |
| `pool_size` | whole number | `10` | connections one process may hold |
| `timeout_seconds` | number | `10` | how long to wait for a free connection |
| `migrate` | true · false | `true` | bring the tables up to date at start; off, `keystone migrate` does it and an outdated database is refused |
| `keep_states` | whole number · `all` | `20` | questions of a chat, counted from the newest, that a person can still change: the state each ended with is kept and the steps between go. `all` keeps every step, as LangGraph does, for a graph of yours that goes back to one |
| `checkpoint_types` | list of text |  | classes of your own that a graph's state may hold, as `pkg.mod:Class`: a checkpoint never rebuilds others |

## voice

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `stt` | settings |  | speech to text (none: nothing is heard) |
| `stt.provider` | text · `{impl: pkg.mod:obj}` | `openai` | how the server is spoken to: `openai` (any server with OpenAI's routes for speech), `qwen` (Qwen3-ASR and Qwen3-TTS on vLLM), a name you registered, or `{impl: pkg.mod:Class}` |
| `stt.base_url` | text |  | the server's address, with its `/v1` (empty: this is off, as where an environment has no such server) |
| `stt.model` | text |  | the model's name there |
| `stt.api_key` | secret text |  | the server's key |
| `stt.timeout_seconds` | number | `60` | how long one request may take |
| `stt.options` | map |  | more fields of each request, as the server knows them |
| `tts` | settings |  | text to speech (none: nothing is read aloud) |
| `tts.provider` | text · `{impl: pkg.mod:obj}` | `openai` | how the server is spoken to: `openai` (any server with OpenAI's routes for speech), `qwen` (Qwen3-ASR and Qwen3-TTS on vLLM), a name you registered, or `{impl: pkg.mod:Class}` |
| `tts.base_url` | text |  | the server's address, with its `/v1` (empty: this is off, as where an environment has no such server) |
| `tts.model` | text |  | the model's name there |
| `tts.api_key` | secret text |  | the server's key |
| `tts.timeout_seconds` | number | `60` | how long one request may take |
| `tts.options` | map |  | more fields of each request, as the server knows them |
| `tts.voices` | text · list of text |  | the voices people may choose from: names the server knows, or for `qwen` a folder that holds one for each |
| `tts.voice` | text · map |  | the voice when none is asked for, or one for each language: `{en: ada, fr: claire}` (default: the first) |
| `tts.sample_rate` | whole number | `24000` | samples a second in what the server sends |
| `languages` | list of text | `["en"]` | languages people speak here, as codes: `[en, de]`. Only these are heard and spoken. `[]`: any the model knows, which it then guesses from a word or two |
| `terms` | list of text |  | names and words the model should expect to hear, beside those of the pack's glossary |
| `answers` | settings |  | how a spoken question is answered |
| `answers.in_parts` | true · false | `true` | in a call, each sentence is said as soon as it is written and checked, while the next is written; should the whole answer turn out otherwise, the call says that it corrects itself (false: once all of it is there) |
| `answers.sentences` | whole number | `3` | sentences at the start of the answer that are read aloud |
| `answers.effort` | `low` · `medium` · `high` |  | how hard the models think, where a model has `effort_params` for it: `low` answers sooner and makes more mistakes that no check finds, as a figure given to the wrong thing (default: as each agent says) |
| `answers.tools_off` | list of text |  | tools no agent of the team has for such a question, as ones that take long: `[make_artifact, run_code]` |
| `calls` | settings |  | live calls, which need `stt` and `tts` (default: none; `calls: {}` switches them on) |
| `calls.pause_seconds` | number | `0.7` | how long a person is quiet when they are done; shorter answers sooner and cuts people off more often |
| `calls.activity` | text · `{impl: pkg.mod:obj}` | `loudness` | what hears whether somebody speaks: `loudness`, a name you registered, or `{impl: pkg.mod:Class}` around a model such as Silero VAD |
| `calls.turn_end` | `{impl: pkg.mod:obj}` |  | what decides how long to wait before a turn is over, as `{impl: pkg.mod:Class}` around a model such as Smart Turn (default: always `pause_seconds`) |
| `calls.tell_after_seconds` | number | `10` | quiet after which a caller is told what is going on; each time it takes half as long again |
| `calls.model` | text |  | the model that says what words mean that are spoken while agents work: stop, a different question, something to add, or nothing (default: the default model) |
| `calls.approvals` | true · false | `false` | an action may be approved by voice, once it was read out to its end and with one of `lines.<language>.yes`; false: only in the chat |
| `calls.agents` | list of text |  | who can be called, of the agents people talk to (default: each of them); a call to another is refused |
| `calls.lines` | settings by name |  | what a call says by itself, for each language, each line in the place of ours: `{en: {stopped: Stopped.}}` (there are some for en, de, fr and es; in any other language it says none unless you write them) |
| `calls.lines.<name>.working` | list of text |  | a question was heard and is worked on; one of these, a different one each time |
| `calls.lines.<name>.still` | list of text |  | the work goes on for long and nothing new can be told of it |
| `calls.lines.<name>.asking` | text |  | a member of the team began to work; {member} is its label |
| `calls.lines.<name>.stopped` | text |  | they had the work stopped |
| `calls.lines.<name>.noted` | text |  | what they said goes to the agent that works |
| `calls.lines.<name>.failed` | text |  | the question could not be answered; why stands in the chat |
| `calls.lines.<name>.corrected` | text |  | the whole answer is another than what they heard of it so far |
| `calls.lines.<name>.not_here` | text |  | something waits for them that is not decided by voice |
| `calls.lines.<name>.typed` | text |  | the agent's browser needs something only they may type, such as a password |
| `calls.lines.<name>.either` | text |  | between the last two options of a question: `or` |
| `calls.lines.<name>.to_approve` | text |  | after an action was read out; {yes} and {no} are the first of `yes` and `no` |
| `calls.lines.<name>.approved` | text |  | they approved it |
| `calls.lines.<name>.refused` | text |  | they refused it |
| `calls.lines.<name>.yes` | list of text |  | the only words that approve an action, so none that slip out: `yes, do it` |
| `calls.lines.<name>.no` | list of text |  | words that refuse it; anything else leaves it for the chat |
| `calls.lines.<name>.stop` | list of text |  | words that stop the work or the voice, known without asking a model |
| `calls.lines.<name>.listening` | list of text |  | words of somebody who only listens; what is being said goes on |
| `calls.most` | whole number | `1` | calls one person may have at once; a new one ends the oldest |
| `calls.most_minutes` | number | `30` | how long one call may last |
| `calls.quiet_minutes` | number | `5` | a call ends when nobody spoke and nothing worked for so long |
| `calls.ticket_seconds` | number | `60` | how long a ticket to begin a call holds; it works once |
| `max_bytes` | whole number | `10000000` | size of one recording |
| `max_chars` | whole number | `20000` | length of one text read aloud; a longer one is refused |

## web

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `search` | settings |  | the search service of `web_search` |
| `search.provider` | text | required | searxng, tavily, brave, exa, langchain, or a plug-in's provider |
| `search.api_key` | secret text |  | the provider's key (use env:NAME, never the key) |
| `search.url` | text |  | the service's address (SearXNG), or another endpoint |
| `search.tool` | text |  | langchain: the search tool to call, as pkg.mod:obj |
| `search.options` | map |  | extra request fields the provider takes |
| `search.timeout` | number | `20` | seconds |
| `search.max_results` | whole number | `5` | results when the model doesn't ask for a number |
| `search.fallback` | list of settings |  | tried in order on failure |
| `search.fallback[].provider` | text | required | searxng, tavily, brave, exa, langchain, or a plug-in's provider |
| `search.fallback[].api_key` | secret text |  | the provider's key (use env:NAME, never the key) |
| `search.fallback[].url` | text |  | the service's address (SearXNG), or another endpoint |
| `search.fallback[].tool` | text |  | langchain: the search tool to call, as pkg.mod:obj |
| `search.fallback[].options` | map |  | extra request fields the provider takes |
| `search.fallback[].timeout` | number | `20` | seconds |
| `fetch` | settings |  | what `fetch_page` may read |
| `fetch.sites` | list of text |  | domains (and their subdomains) whose addresses the model may write itself, in answers too |
| `fetch.blocked_sites` | list of text |  | domains (and their subdomains) closed to agents: not read, not even through a redirect, left out of what a search finds, and not opened by their browser. A person who has the computer in hand may open them |
| `fetch.robots` | true · false | `false` | reads only what a site's robots.txt lets this reader open |
| `fetch.user_agent` | text | `keystone-agents` | the name the reader gives itself, and is meant by in a robots.txt: my-library/1.0 (+https://…) |
| `fetch.agreed_sites` | list of text |  | domains (and their subdomains) that agreed to be read, whatever their robots.txt says |
| `fetch.max_pages` | whole number | `20` | pages one question may read, over all its agents |
| `fetch.in_browser` | true · false | `true` | a page that refuses a plain reader, doesn't answer it or shows it next to nothing is opened in the browser of the person's computer, where the project has computers |
| `fetch.allow_networks` | list of text |  | private networks that may be read, as CIDR (an intranet); all others are refused |
| `fetch.max_bytes` | whole number | `3000000` | size of one page |
| `fetch.max_pdf_bytes` | whole number | `30000000` | size of one PDF, read in a process of its own |
| `fetch.timeout` | number | `20` | seconds for the whole page, redirects included |
| `fetch.pause` | number | `1` | seconds between two pages of one site: several at once look like an attack, and get everybody here shut out |
| `fetch.show_chars` | whole number | `12000` | text shown at once; the rest stays held |

## environment

Read from the environment or a `.env` file, not from `keystone.yaml`.

| Setting | Takes | Default | Meaning |
|---|---|---|---|
| `KEYSTONE_PROJECT` | path | `keystone.yaml` | the project file |
| `KEYSTONE_SECRETS_DIR` | path |  | folder that `secret:name` values are read from (default: `secrets`) |
| `KEYSTONE_LOG_LEVEL` | `debug` · `info` · `warning` · `error` | `info` | how much the server writes to its log |
