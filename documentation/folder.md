# A folder for each person

Files that all agents of a person share, in every chat. **A table that one agent saves, another opens days later and cites, with its first source, units and time.**

## Try it

```yaml
agents:
  clerk:
    kind: worker
    tools: [loans, save_data, save_text, open_file, list_files]
  writer:
    kind: worker
    tools: [open_file, list_files]
```

1. *"Save this month's loans."* The clerk calls `save_data({p1.rows}, "loans.csv")`. The file is a plain CSV.
2. In another chat: *"What do our loans look like?"* The writer calls `open_file("loans.csv")`, and has the clerk's result again: it can cite each figure, and is told where they are from and as of when.

A folder for people only, without agents: add an empty `folder: {}`.

| Tool | What it does |
|---|---|
| `save_data(result, file)` | write a held result, or one list of it, as `.csv` |
| `save_text(file, text)` | write a text as `.md` or `.txt`; figures by reference |
| `open_file(file)` | data as a held result, a text or PDF as passages |
| `list_files()` | what is there, and who wrote it |

On a [computer](computer.md) the folder also lies in `files` in the terminal, and what a command writes there is kept.

## What code sees to

- **One writer for each file.** Another agent is told to write a file of its own. The person may replace or delete any.
- **No typed figures.** Data gets in from a held result or from a program. A number in a text that is neither the person's own nor held is refused.
- **What is known stays known.** What came from a page is still from outside when it is read back. What a program made counts as worked out, not as a source.
- **Theirs only.** Each person has a folder of their own; somebody who isn't signed in has none.

## Over HTTP

| Route | What it does |
|---|---|
| `GET /folder` | `files`, each with `path`, `size`, `by` (the agent; `null`: the person), `how` (`data`, `text`, `program`, `person`), `source`, `as_of`, `at`, `thread_id`, `from_code`, `from_outside`; and `bytes` of `most_bytes` |
| `GET /folder/{path}` | the file |
| `PUT /folder/{path}` | a file of the person's, its bytes as the body. It replaces one of that name. `Loans.csv` beside `loans.csv` is refused: some disks take the two for one file |
| `DELETE /folder/{path}` | delete it |

The client hears of an agent's files as `keystone.folder.saved`.

## From Python

`keystone serve` makes the folders by itself. In a program of your own:

```python
from keystone.core.principal import Principal
from keystone.folder import Folder

folder = Folder(ks)                    # before the first question
await folder.put(Principal(user_id="ana"), "plan.csv", b"month,events\n")
```

## Settings

| Setting | Default | What it does |
|---|---|---|
| `folder.dir` | `var/folders` | where the folders are kept |
| `folder.max_bytes` | 25,000,000 | size of one file |
| `folder.max_files` | 500 | files of one person |
| `folder.max_total_bytes` | 500,000,000 | size of all files of one person |

`features.folder: false` switches it off. The files lie on the server's disk: with several servers, give them a shared one.
