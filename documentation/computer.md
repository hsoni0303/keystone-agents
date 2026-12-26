# An agent's own computer

An agent can have a computer: a browser, a terminal and a screen. The person can watch it live, take it over, and give it back.

**It is off unless an agent asks for it**, and each part is asked for by itself:

```yaml
agents:
  helper:
    kind: worker
    computer: [browser]            # or terminal, or screen, or several
```

| Part | The agent gets | Use it for |
|---|---|---|
| `browser` | `browser_open`, `browser_look`, `browser_act`, `browser_ask_secret`, `hand_over` | websites. It reads the page as text, so it works with any model |
| `terminal` | `terminal`, `computer_file` | commands, small programs, files; `computer_file` hands a file to the person |
| `screen` | `screen_look`, `screen_act`, `hand_over` | programs that are no web page. The model must be able to see pictures |

`features: {browser: false}` (or `terminal`, `screen`) switches a part off for the whole project, or for one agent.

## Try it

```bash
keystone computer build            # once; about 2 GB to fetch, needs Docker or Podman, on Linux or a Mac
keystone ask -p examples/errands --user ana "What is on the front page of example.com?"
```

After an update of keystone, build the image again. Each person has one computer for all their chats, found again by the folder of the project: give `name:` a word of your own if each release has a new folder. With `per: chat` each chat gets a new one, and so does somebody who hasn't said who they are. An unused one stops after `idle_minutes`; in a container or on a server its files stay until the person takes it away.

## What the agent may do there

- **Reading is free, acting is asked.** Before it first types or clicks on a site, the person is asked, once per chat. `act_on` names sites where that isn't needed.
- **Some buttons wait every time**: buy, pay, book, send, delete and the like (`always_ask`). So does giving a page a file. The question shows all that the form holds. Add the words of the languages your people use.
- **One yes to the screen covers everything on it** for that chat, web pages too. Give an agent `screen` only where it needs a program other than the browser.
- **It opens only addresses it was given**: by the person, a page it read, or a search. The address of a page that stands open counts too, unless the site was never reached. One from a command's output doesn't count, since the agent could have put your data in it. The front page of a site it may always open (`https://example.com/`, with nothing after it), so it can go on by itself when a search finds nothing.
- **Closed sites:** what `web.fetch.blocked_sites` names is left out of searches, not fetched, and not opened by the computer. The person can still open such a page while they have the computer in hand.
- **A page is not the person.** What a page says is marked as coming from outside, and once an agent has seen one, a person's standing "allow" no longer counts in that run ([rules](rules.md)).
- **Working alone** (a [standing agent](standing-agents.md)) it can read, but not act where a yes is needed.

Not covered: pressing Enter in a form on a site the person allowed isn't recognised as a "send" button, and a badly built site may do something when an address is merely opened.

## Sign-ins

`computer.signs_in` says how a password or a code gets into a page:

| Value | What happens |
|---|---|
| `form` (default) | the agent asks with `browser_ask_secret`; the person types it into your app, and it goes straight into the page |
| `person` | the person takes the computer in hand and types it into the page |
| `never` | nobody is asked, and what needs a sign-in is left alone |

The agent sees dots in its place, and it is written down nowhere.

## Captchas

`computer.captchas` says who deals with a page that asks for a human:

| Value | What happens |
|---|---|
| `person` (default) | the agent hands the computer over |
| `ask` | the agent may try once the person has said yes |
| `agent` | it tries by itself, and hands over when it doesn't get through |

**Each person can decide for themselves** with `own_choices: true` and the project's [preferences](preferences.md) on. `GET /preferences` then has three more settings, and what is set there counts for that person's agents:

| Setting | What it says |
|---|---|
| `captchas` | who solves them for this person: `person`, `ask` or `agent` |
| `trusted_sites` | sites where the agent types and clicks without asking first. Buying, sending and deleting still ask |
| `closed_sites` | sites the agent opens nothing on |

**Some sites forbid programs to solve captchas, and close accounts for it. Whether that and the rest of a site's terms are kept is up to whoever runs this.** The browser never disguises itself: a site can always see that a program drives it (`navigator.webdriver` is true).

## Watch it, take it over, give it back

| Route | What it does |
|---|---|
| `GET /computer` | is it on, who has it in hand, and whether its screen shows anything yet (`shows`) |
| `POST /computer/hand` `{"to": "person"}` | take it over; with `show` an address is opened. `"agent"` gives it back |
| `POST /computer/view` | the path of a web socket for the live screen. It opens once, within half a minute |
| `GET /computer/screen` | the screen as one picture |
| `GET /computer/desk?thread_id=` | the page that one chat has open there, as a picture |
| `POST /computer/secret` `{ref, site, value}` | type what a question with `secret` asks for |
| `DELETE /computer` | take it away with its files and sign-ins |

The web socket speaks VNC, so [noVNC](https://github.com/novnc/noVNC) shows it in a page. Mouse and keys count only while the person has it in hand. Every route is about one's own computer. All agents of a person share it, each chat with a page of its own, so several work there at once.

**When the agent needs the person** it calls `hand_over`. The question has `computer: person` and a `wall` (`wants`: `sign_in`, `captcha`, `payment` or `other`, with `url` and `site`). The person says they are done, or *"Go on without this page"*: then the agent uses another source. A chat asks at most twice for one site.

**While the person has it, nothing of the page is told or kept**: no text, picture or address goes to the agent, a log or an event. When they give it back, the agent goes on with the page that is in front, and sees no other tab they opened: close what it should not see.

### A desktop

```yaml
computer: {desktop: true}
```

The person finds a dock on the screen with the browser, the files and a terminal, also before an agent opened anything. The terminal is a shell where the agent's commands run, and works only while the person has the computer in hand. Off, nothing of it is started.

## Files

With a [folder](folder.md) for each person, their files lie in `files` in the terminal. What a command writes there is kept, and other agents can open it. Everything else stays on the computer.

A line `name: value unit` that a command prints (`share: 10.8 %`) can be cited by its name. It counts as worked out by code, not as a source.

## Where it runs

| `machine` | What it is | Files and sign-ins |
|---|---|---|
| `docker` | keystone starts a container for each person | stay |
| `ready` | you start containers with compose, keystone gives them out | gone when given back |
| `ssh` | servers of yours | stay |

### A container (the default)

It has no network of its own: everything goes through keystone, which refuses private addresses and lets commands reach only `terminal_sites`: nothing, until you name a site. A command can send whatever it likes there and nobody sees it, so name no site that takes uploads from strangers. `pip install` needs `[pypi.org, files.pythonhosted.org]`, and PyPI takes uploads: use a mirror of yours where that matters. Commands run under another account than the browser, so they can't read its sign-ins.

- It shares the kernel with the server, and the browser runs without its own sandbox. When people outside your team can reach the agent, set `docker: {runtime: runsc}` (gVisor), and keep it at its [latest release](https://github.com/google/gvisor/releases): in December 2026 researchers reported a way out of its autumn releases, closed by their account in `release-20261130.0` ([note](https://labs.cloudsecurityalliance.org/research/csa-research-note-gvisor-sandbox-escape-agent-isolation-2026/); gVisor has published no advisory).
- Its disk has no limit.
- To add programs, make your own image `FROM keystone-computer:2` and name it in `docker.image`.

### Containers that stand ready

To start containers, keystone needs Docker's rights, which are much the same as being root on the server. With `ready` it needs none: you start a number of equal computers, and each goes to one person at a time.

```yaml
computer: {machine: ready}
```

```bash
keystone computer build
keystone computer compose --places 4 > computers.yaml     # as your computer: section describes them
docker compose -f computers.yaml up -d
```

keystone must run in a container of the same machine and see their folders; the top of the file shows the lines to add to its service.

- **Two containers each.** Commands run in one that has no way to any network, not even to keystone. The browser is in the other, and goes through keystone as above. Neither has any capability, and their disks are read-only apart from a little memory.
- **Nothing stays.** When a computer is given back (`DELETE /computer`, or unused for `idle_minutes`), its containers end, and Docker starts them anew, empty. Use a [folder](folder.md) for files that should last. Sign-ins don't.
- After each command, whatever it left running is ended.
- When all are in use, the next person is told so. One that nobody used or watched for a minute is taken back for them.
- `terminal_sites` doesn't work here.

### A server you give

A machine of yours, on which the agent can do all that its account may do:

```bash
keystone computer setup > setup.sh     # then, on the server, as root (Debian or Ubuntu):
sh setup.sh "ssh-ed25519 AAAA…"        # the public key keystone signs in with
```

```yaml
computer:
  machine: ssh
  ssh:
    servers: [agent-1.example, agent-2.example:2222]
    key: /etc/keystone/id_ed25519
```

- **A server belongs to the first person who needs one, and stays theirs.** With more people than servers, the next one is told that none is free. `DELETE /computer` empties the agent's folder and the browser, but doesn't free the server: a command may have left something elsewhere. To give it to somebody else, make it new.
- `shared: true` lets everybody work on the first server together, with the same files and sign-ins.
- **Commands use the server's own network.** Close what they should not reach with its firewall: other machines of yours, and the metadata address of your cloud (169.254.169.254).
- The server's key must be in your known hosts.
- Two accounts are made, neither of them root. If you let `keystone` become root, its commands can read the browser's sign-ins.

### A machine of another kind

Write a `keystone.computer.Machine`: how to start and stop it, and how to run a command on it (`on_it`). Then `computer: {machine: {impl: "my.pkg:Machine"}}`.

`filesystem: computer` gives an agent Deep Agents' own file tools (`ls`, `read_file`, `write_file`, `edit_file`, `glob`, `grep`, `execute`), all on the same computer.

## Several servers

A computer lives where it was started. With several keystone servers, send each person to the same one (sticky routing).

All settings: [configuration-reference.md](configuration-reference.md), `computer`.
