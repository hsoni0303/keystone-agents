# Channels and threads

A **thread** is a chat. A **channel** is a topic that several threads stand under, such as *Spring programme*. A thread is in one channel or in none, and everything a chat can do (memory, files, approvals, coming back days later) works the same in both.

An agent that you give the tool can also **start a thread itself**: a long piece of work gets a chat of its own, beside the one where it was asked for, and the server works on it.

## Try it

`examples/library` has it switched on. Any project gets it by giving an agent the tools:

```yaml
agents:
  librarian:
    kind: worker
    tools: [branch_figures, open_thread, open_channel]
storage: {url: env:KEYSTONE_DATABASE_URL:-}   # without a database they are gone when the process ends
```

```bash
keystone serve -p examples/library
```

1. The person asks: *"Look into the loans of Harbour and of Old Town, each in a separate chat."*
2. The agent opens two threads and says that they are under way. The client gets `keystone.thread.opened` for each, with its id and title.
3. The server works on both, also when the person closes the page or the server restarts.
4. `GET /threads/{id}/opened` shows how each stands: `working`, `waiting` (for the person), `finished`, `failed` or `cancelled`.

By default the new chat goes to the agent the person talks with. `directs: [analyst]` on an agent names others it may give work to; `own` stands for the agents the person made. The person's message goes along word for word. What the model adds is a title and, where the message doesn't say it, which part of it this chat is for (`about`). "Do the same for Hill" needs the chat it was said in: `with_chat` gives the last messages along.

With three more tools an agent follows such work: `work_status` (how each piece stands, and its result), `follow_up` (a change or a further question, in the same chat) and `change_work` (stop, resume, delete; also change the time of a [standing agent](standing-agents.md)). The person is asked before anything is deleted or a job is changed. [One assistant that hands work on](assistant.md) puts it all together.

**One piece after another.** A piece that needs the results of others names them in `after`: it waits as `working`, begins once they have ended, and gets what they found. Split only what can't be one answer. Measured on one question with 173 facts to find (2026-12-25): one agent found 167 of them in 44 seconds with 136,000 tokens; split over chats that waited for each other it was 161 in 113 seconds with 364,000.

**The person's other chats.** `read_chats` lists the chats they had, or gives the last answer of one. `change_chats` renames, pins, puts away, brings back, stops and deletes them; deleting takes the person's yes. What was asked as incognito is in neither.

If only people should make channels, add an empty `channels: {}` to the project and name no tool.

## Settings

| Setting | Default | What it does |
|---|---|---|
| `channels.open_threads` | `allow` | whether an agent with the tool opens threads: by itself (`allow`), after the person's yes (`ask`), or not (`never`) |
| `channels.open_channels` | `ask` | the same for channels |
| `channels.threads_per_question` | 5 | threads one question may open |
| `channels.tell_when_done` | `false` | the person is told [when such work has ended](assistant.md#being-told-when-it-has-ended) |
| `channels.long_work` | `here` | `send_on`: longer work [leaves the assistant's chat](assistant.md#longer-work-leaves-the-chat), by code |
| `channels.most` | 50 | open channels a person may have |

`features.channels: false` switches all of it off.

## Over HTTP

| Route | What it does |
|---|---|
| `GET /channels`, `POST /channels` | the person's channels, archived ones too; a new one (`name`, `about`), or the open one of that name |
| `GET`, `PATCH`, `DELETE /channels/{id}` | read, rename, describe or archive one; delete it. Its threads stay, in no channel |
| `GET /channels/{id}/threads` | its threads, the newest first, in pages (`limit`, `after`) |
| `PUT /threads/{id}/channel` | place a thread: `{"channel": "…"}`, or `null` for none |
| `GET /threads/{id}/opened` | what agents opened from a thread |
| `GET /work` | all that agents opened for the person, the newest first, in pages: each as in `GET /threads`, with `depth`, `channel` and `asked_in` (the chat it was opened from) |

Everything belongs to one person. Somebody else's channel or thread is answered with 404.

## What an agent may not do

The task of a new thread is written by a model, which may just have read a web page or a file. So code sees to this, whatever the model writes:

- **The task is not taken for the person's words.** The first message carries `name: "keystone_agent"`. Memory learns nothing from it, and it doesn't make a number or an address the person's own. What the person had really said goes along beside it.
- **A task holds no figure but the person's own.** Anything else is read anew in the new thread, so it is checked there like any other. An address must come from the person or from a result.
- **No chain.** A thread that an agent opened can't open more, and agents that run by themselves can't open any.
- **An incognito chat** opens incognito threads.
- **Deleting a chat** also removes what the person had said there from the threads opened from it.

## From Python

`Channels` is made for you when the project uses it. To keep channels somewhere else, give a store of your own (the protocol `ChannelStore`), before `create_app`:

```python
from keystone.core.principal import Principal
from keystone.channels import Channels

channels = Channels(ks, {"open_channels": "allow"}, store=MyChannels())
await channels.add(Principal(user_id="ana"), "Spring programme")
```

Threads are worked on by a server. In a script without one, `open_thread` says so, and the agent does the work where it is.

**A channel or a [binder](binders.md)?** A channel sorts chats by topic; a binder is for chats that should know the same things. A chat can be in both.
