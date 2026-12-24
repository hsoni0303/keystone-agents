# An agent's own computer

An agent can have a computer: a browser, a terminal and a screen, with files and sign-ins that are still there next week. The person can watch it live, take it over, and give it back.

**It is off unless an agent asks for it**, and each part is asked for by itself:

```yaml
agents:
  helper:
    kind: worker
    computer: [browser]            # or terminal, or screen, or several
```

| Part | The agent gets | Use it for |
|---|---|---|
| `browser` | `browser_open`, `browser_look`, `browser_act`, `browser_ask_secret`, `hand_over` | websites. It reads the page as text, so it is quick and works with any model |
| `terminal` | `terminal`, `computer_file` | commands, small programs, files; `computer_file` hands a file to the person |
| `screen` | `screen_look`, `screen_act`, `hand_over` | programs that are no web page. The model must be able to see pictures |

`features: {browser: false}` (or `terminal`, `screen`) switches a part off for the whole project, or for one agent.

## Try it

```bash
keystone computer build            # once; about 2 GB to fetch, needs Docker or Podman
keystone ask -p examples/errands --user ana "What is on the front page of example.com?"
```

After an update of keystone, build the image again.

Each person has one computer for all their chats. They are found again by the folder of the project: give `name:` a word of your own if each release has a new folder. With `per: chat` each chat gets a new one. Somebody who hasn't said who they are always gets one for the chat. An unused one stops after `idle_minutes`; its files stay until the person takes it away.

## What the agent may do there

- **Reading is free, acting is asked.** Before it first types or clicks on a site, the person is asked, once per chat. `act_on` names sites where that isn't needed.
- **Some buttons and links wait every time**: buy, pay, book, send, delete and the like (`always_ask`), on every site. So does giving a page a file. The question shows all that the form holds. Add the words of the languages your people use.
- **A link that leads to another page is reading.** One that leads nowhere is a button in disguise, and is asked about like one.
- **A click on the screen says what it hit.** The model points at a place in a picture, and can miss. Where the place is on a web page, the agent is told which button or link it really was.
- **It opens only addresses it was given**: by the person, by a page it read, or by a search. An address from a command's output or from a file of its own doesn't count, since the agent could have put it together itself, with your data in it. If it needs one, name the site in `act_on`.
- **It gives a page only files from its work folder**, never the browser's own.
- **Passwords go past it.** It asks for one with `browser_ask_secret`; the person types it into your app, and it goes straight into the page. The agent sees dots, also where the page repeats it in its address or title, and it is written down nowhere.
- **A page is not the person.** What a page says is marked as coming from outside. That lowers the risk that a page talks an agent into something; the questions above are what stops it. Once an agent has seen a page or the screen, a person's standing "allow" no longer counts in that run ([rules](rules.md)).
- **Working alone** (a [standing agent](standing-agents.md)) it can read, but not act where a yes is needed.

What this doesn't cover:

- Pressing Enter in a form on a site the person has allowed isn't recognised as a "send" button.
- A site can do something when an address is merely opened. A well-built one doesn't.

## Watch it, take it over

| Route | What it does |
|---|---|
| `GET /computer` | is it on, and who has it in hand |
| `POST /computer/hand` `{"to": "person"}` | take it over; `"agent"` gives it back |
| `POST /computer/view` | the path of a web socket for the live screen. It opens once, within half a minute |
| `GET /computer/screen` | the screen as one picture |
| `POST /computer/secret` `{ref, site, value}` | type what a question with `secret` asks for |
| `DELETE /computer` | take it away with its files and sign-ins |

The web socket speaks VNC, so [noVNC](https://github.com/novnc/noVNC) shows it in a page. Mouse and keys count only while the person has the computer in hand; the agent waits until they give it back. Every route is about one's own computer: none takes a person's name.

## Where it runs

### A container (the default)

Started by keystone, one for each person. It has no network of its own: everything goes through keystone, which refuses private addresses, and lets commands reach only `terminal_sites`: nothing, until you name a site. A command can send whatever it likes there and nobody sees it, so name no site that takes uploads from strangers. `pip install` needs `[pypi.org, files.pythonhosted.org]`; subdomains count, and PyPI's own takes uploads. Where that matters, use a mirror of yours. keystone also checks that a connection greets the site it asked for. It can't see inside an encrypted connection, so a large network that serves many customers may still pass a request on to another one. Commands run under another account than the browser, so they can't read its sign-ins.

- It shares the kernel with the server, and the browser runs without its own sandbox. When people outside your team can reach the agent, set `docker: {runtime: runsc}` (gVisor), and keep it at its [latest release](https://github.com/google/gvisor/releases): in December 2026 researchers reported a way out of its autumn releases, closed by their account in `release-20261130.0` ([note](https://labs.cloudsecurityalliance.org/research/csa-research-note-gvisor-sandbox-escape-agent-isolation-2026/); gVisor has published no advisory).
- It needs a Linux host: keystone and the container share a socket in a folder.
- Its disk has no limit.
- To add programs, make your own image `FROM keystone-computer:1` and name it in `docker.image`.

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
- `shared: true` lets everybody work on the first server together, with the same files and sign-ins: for one person, or a team.
- **Commands use the server's own network.** The browser still goes through keystone. Close what commands should not reach with the server's firewall: other machines of yours, and the metadata address of your cloud (169.254.169.254).
- The server's key must be in your known hosts. One that isn't there, or has changed, is refused.
- Two accounts are made, neither of them root. If you let `keystone` become root, its commands can read the browser's sign-ins.

### A machine of a provider, or of another kind

Write a `keystone.computer.Machine`: how to start and stop it, and how to run a command on it (`on_it`). Then `computer: {machine: {impl: "my.pkg:Machine"}}`.

### Deep Agents' own file tools

`filesystem: computer` gives an agent `ls`, `read_file`, `write_file`, `edit_file`, `glob`, `grep` and `execute`, all on the same computer.

## Several servers

A computer lives where it was started. With several keystone servers, send each person to the same one (sticky routing).

All settings: [configuration-reference.md](configuration-reference.md), `computer`.
