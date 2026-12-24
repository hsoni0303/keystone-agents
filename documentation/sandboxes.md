# Sandboxes: when one fails, and several of them

Code that a model writes runs in a sandbox: a container without a network, made for one task and thrown away after it.
Containers fail: the machine runs short of memory, Docker restarts, somebody removes the wrong one. This page is about
what happens then, and about having more than one machine to run them on.

Nothing has to be switched on for a task to survive the loss of its sandbox. Spares and several places are your choice.

## When a sandbox fails during a task

A data task is a conversation: the model sends a step of code, sees what it printed, sends the next. What the steps
made (tables, variables, files) lives in the container. When the container is gone:

1. The task gets another sandbox at once: a spare if there is one, otherwise a new one.
2. The server runs the finished steps again there, in order. It does not ask the model. A list the first run fetched is
   put in as it was then and not fetched anew, so the figures can't shift between two steps.
3. The next step runs. If the failure fell between two steps, the model never knows. If it fell during a step, the
   model is told that this step did not finish and that everything earlier is there. The server never runs an
   unfinished step again by itself: it may be the step that broke the sandbox.

The server also compares what the repeated steps made with what they had made the first time. Names that came out
different (code that reads the clock, for example) are named to the model, and stand in the answer's notes.

Sometimes the earlier steps can't be repeated in the time that is left. The model is then told what is lost and
starts from its inputs again. A task moves three times at most.

A step that uses more memory than the sandbox has is something else: the code is at fault, not the sandbox. The task
moves too, and the model is told "used more memory than the sandbox has", so that it writes the step differently.

## Spares: sandboxes that stand ready

```yaml
sandbox:
  max_running: 8
  ready: 2          # default 0
```

`keystone serve` then keeps two containers started, with Python and pandas already loaded. A task takes one instead of
waiting for a start, and another is started in its place. Measured on one shared machine (medians of 20 tasks):

| | without spares | `ready: 2` |
|---|---|---|
| until the first step has run | 1.9 s | 0.9 s |
| next step after the container was killed, three finished steps repeated | 2.6 s | 1.7 s |
| memory of one that waits | none | about 60 MB |

- A spare is used once, by one person's task, and then removed. It never passes from one person to another.
- Spares count in `max_running`, but keep nobody waiting: when all room is needed, tasks take them.
- Each is asked regularly whether it still answers, and replaced if not, or when its time is nearly over.
- They are for data tasks. An agent's own sandbox (`filesystem: sandbox`) starts when its chat first needs it.

In your own Python program, call `await keystone.open()` first and `await keystone.close()` at the end, as for a database.
Without `open`, everything works and no spares stand ready.

## Files of an agent's own sandbox

An agent with `filesystem: sandbox` keeps its files in a container that lasts as long as the chat is in use. After each
command that may have changed something, the server keeps a packed copy of the work folder. When the container
fails, or ends because its time is over, the next one starts with those files. Programs that were running are gone, and
the agent is told so.

```yaml
sandbox:
  keep_files: true    # the default; false keeps no copy
  keep_mb: 50         # the largest copy kept for one chat, packed (at most 200)
  dir: var/sandboxes  # where, relative to the project
```

The copy belongs to one person and one chat, only the server's user can read it, and it is deleted with the chat. If
the files grow past `keep_mb`, the agent is told that the next sandbox
would have them as they were before that command. The copies lie on the server's own disk:
with several servers, one server does not see another's.

## Several places

```yaml
sandbox:
  max_running: 8
  ready: 2
  places:
    - name: here
    - name: annex
      docker: {host: "ssh://keystone@annex"}   # another machine's Docker
      max_running: 4
    - name: own
      backend: {impl: "our_code.sandboxes:Hosted"}
```

Work goes to the place with most room. `docker` and `max_running` fall back to the settings above them. The images must
be there: run `keystone sandbox build` on each machine.

A place where three sandboxes in a row fail to start is **left out**: for 30 seconds, then 60, 90 and so on, up to five
minutes, each time with some chance in it so that several servers don't all come back at once. Work goes to the others
meanwhile. When the time is over, one trial sandbox is started there; if it answers, the place is taken back. Work
that is already running at a place stays there. With one place only, it is left out in the same way: tasks are told so at
once instead of each waiting for a start that fails.

When every place is left out, nobody waits in the dark: the task fails at once, and the agent can say that code can't
be run just now. Each such request also has the places tried again, every five seconds at most, so the first one that
works is found soon.

**Several servers that share a place** know nothing of each other. `max_running` is one server's own limit: with three
servers and room for twelve containers, give each four. Each server finds out by itself that a place fails.

**What a crash leaves behind:** every container carries its project and its server as labels. A server that starts
removes those of this project whose server no longer lives on this machine, and touches no others. A container also ends itself when
no server has asked for it for two minutes, which covers a machine nobody comes back to.

## To see what goes on

```console
$ keystone sandbox status
here: works. Docker on this machine; each server may have 8 at once
  3 of this project's server 9f31c2.41877.1766480000
  1 of other projects
annex: can't be used. Docker at ssh://keystone@annex: Docker does not answer: ...
```

It ends with code 1 when a place can't be used, so a script can ask it. It asks Docker, not the server. What the server
itself knows is in Python:

```python
state = keystone.data_tasks.state()
state.ready, state.running, state.chats, state.waiting   # now
state.left_out                                           # places that can't be used now
state.started, state.moved, state.failed                 # since the server began; moved: {"stopped": 2, "memory": 1}
state.places                                             # the same for each place, with why it is left out
```

With `observability.metrics` on, `/metrics` has the same as `keystone_sandboxes`, `keystone_sandbox_moves_total` and
others ([observability](observability.md)), and there is an alert for a place that stays left out.

Events, in the stream of a run and for `keystone.core.events.subscribe`:

| Event | When | What it carries |
|---|---|---|
| `sandbox.moved` | a sandbox failed and the work went on in another | `why` (`stopped`, `memory`, `ended`, `late`), `repeated`, `lost`, `changed`, `seconds` |
| `sandbox.left_out` | a place is not used for a while | `place`, `why`, `seconds` |
| `sandbox.taken_back` | sandboxes start there again | `place` |

Every setting is in the [configuration reference](configuration-reference.md). A `backend` of your own may have
`alive()` and `ran_out_of_memory()`; without them a command is run in it to see whether it lives. Moving on, spares and
leaving a place out work the same over it.

## Limits

- Writing code needs a model that can be made to call a tool. With one that refuses this, the coder asks without it and goes on when the model calls the tool by itself.
- What is repeated is code. A task with one step of ten minutes needs up to ten minutes to move on; when that is
  more than half of the time it has left, the model is told and decides.
- A program that ran in the background of an agent's own sandbox does not come back.
- Podman, and another machine over `ssh://` or `tcp://`, go through the same commands but have not been tried in our tests.
