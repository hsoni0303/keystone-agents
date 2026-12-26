# keystone-agents guide

keystone-agents is a Python library for agents whose answers can be checked: the model says which figure goes where, and code looks it up, writes it and checks it. This guide takes you from a first agent to an app many people use. **New here? Read [Getting started](getting-started.md), then [One use case from start to finish](from-start-to-finish.md):** a theatre's front desk, built step by step up to a server. After that, open the page you need.

## Pages

1. [Getting started](getting-started.md): install, a first worker in ten lines, in Python and as a project.
2. [One use case from start to finish](from-start-to-finish.md): data, words, documents, a team, approval, tests, serving.
3. [Your first team](first-team.md): an orchestrator and workers, in YAML and in Python.
4. [Multiple leads and nesting](multiple-leads-and-nesting.md): several entry agents, teams inside teams, a lead used as a member.
5. [Members that work together](working-together.md): ask a member again, notes between members, a board of the team's work.

- [Which model for what](models.md): the chat model and the two for speech, and those we tested with.
- [Tools](tools.md): ready-made ones, your own, from MCP servers, and an MCP server from your API.
- [Swarm: the same work for each of many things](workflows.md): a lead writes it down in phases, and code gives each row of a list to a member.
- [Deep research](research.md): a question that takes many sources, looked into over several rounds, on evidence found again in its source.
- [Going on while a slow tool works](slow-tools.md): what an agent need not wait for.
- [Searching documents](rag.md): folders of documents agents search and cite.
- [Files agents make](artifacts.md): charts, reports, workbooks, slides, exports, and kinds of your own.
- [Diagrams](diagrams.md): how something goes, who is under whom, drawn from what your tools return.
- [Small web apps](apps.md): a page to filter, compare and add up held data, made in a chat and shown behind walls.
- [Requests somebody else approves](requests.md): an agent drafts, one person sends, another decides.
- [Memory](memory.md): what agents remember about people, and how people control it.
- [Changing agents while the app runs](editing-agents.md): new versions, history, going back.
- [Agents elsewhere (A2A)](a2a.md): offer your agents to other systems, and use theirs.
- [Standing agents](standing-agents.md): agents that run on a schedule or when something changes.
- [One assistant that hands work on](assistant.md): one lasting chat for each person, and longer work done by others that it follows.
- [Channels and threads](channels.md): chats under topics, and work an agent starts in a chat of its own.
- [Agents that people make](own-agents.md): made with one sentence and one yes, with rights that never grow.
- [Binders](binders.md): instructions, files and memory for some of a person's chats.
- [Shared chats](shares.md): a link to a copy of a chat.
- [Notes](notes.md): a person's own short texts, and answers they keep.
- [Skills](skills.md): how a person wants some work done, written once and followed by their agents.
- [Preferences](preferences.md): language, time zone, currency, and settings of your app's own.
- [Notices](notices.md): one list of what happened while the person was away.
- [A brief each morning](brief.md): what waits, what is due, what happened and sections of your own, once a day for who wants it.
- [Finding a chat](search.md): search over one's own chats.
- [Limits for each person](limits.md): requests a minute, and questions at once.
- [Keeping a question in bounds and on its aim](bounds-and-aim.md): what a question costs, limits, an advisor, a rubric, a check of what sources are cited for.
- [A folder for each person](folder.md): files that all their agents share, and figures that keep their source.
- [To-do lists](todos.md): what agents suggest and people decide, and everything that waits for a person in one list.
- [Standing rules](rules.md): what agents may do without asking, must ask about, or never do, set by each person.
- [An agent's own computer](computer.md): a browser, a terminal and a screen, in a container or on a server you give; watched and taken over.
- [Sandboxes](sandboxes.md): what happens when one fails during a task, spares that stand ready, several machines.
- [Mail and calendar](connectors.md): each person's own accounts; agents read and draft, only the person sends.
- [Voice](voice.md): spoken questions, and answers read aloud.
- [Live calls](live-calls.md): talk with an agent, and speak into its answer.
- [Chat apps](chat-apps.md): people talk to your agents from Telegram, or an app of your own.
- [Observability](observability.md): traces, metrics, logs, what people think of answers, and judges.
- [Evals](evals.md): questions with checked answers, run before and after a change.
- [Agents that learn](improve.md): lessons from test questions an agent got wrong, kept only when they help.
- [Server and UI](server-and-ui.md): serve agents over HTTP, with your own sign-in; every route and event.
- [Keeping chats and runs](storage.md): a database, late answers, restarts, several servers.
- [Deploy](deploy.md): what to run and set in production.
- [Ours, the library's, or your own](ours-or-yours.md): what you can swap, part by part.
- [Configuration reference](configuration-reference.md): every setting.
- [Packs](../packs/README.md): teaching agents your domain's words and rules.

## The examples

[One use case from start to finish](from-start-to-finish.md) builds a theatre's front desk (`examples/theatre`). Most other pages use a small shop: sales, returns and support tickets (`examples/shop`, `packs/shop`). Others read attached files, answer from a museum's documents, search the web, plan a volunteer rota and make a library's reports and draft its purchases.
