# Small web apps

"Make me a page where I can pick a branch and see its loans." An agent can answer that with a small web app: one HTML page that works in a browser, with the data in it. A person filters, searches, compares and adds up without asking again.

A model writes the page's code. Code of keystone puts the figures in, tries the page in a real browser before anyone gets it, and shows it where it can reach nothing.

It is **off** until you switch it on.

## Switch it on

```yaml
artifacts:
  browser: docker                 # tries each page before it is handed over
  kinds:
    app: {enabled: true}

agents:
  librarian:
    kind: worker
    description: Keeps the figures of a city library.
    tools: [branch_figures, monthly_loans, query, calculate, make_artifact]
```

`browser: docker` needs Docker and the image of [an agent's own computer](computer.md): build it once with `keystone computer build`. The page is opened in a new container without a network, which is gone afterwards. It is never a person's own computer, where their sign-ins are.

Without `browser:` apps are made too. Each then carries the note "the page has not been opened in a browser before it was handed over".

In Python:

```python
from keystone.agents import Keystone

ks = Keystone.from_yaml("keystone.yaml")
reply = ks.ask_sync("A page where I can pick a branch and see its loans", thread_id="t1")
page = reply.artifacts[0]
print(ks.file("t1", page["id"], page["files"][0]["name"]))      # open it in a browser
```

"Make the total bigger" in the same chat makes a new version. The earlier one stays.

A page is the longest thing a writer writes: with qwen3.8-flash-next a question that made one took 1 to 3 minutes in the last nine tries, a change half a minute to a minute. `artifacts.model` gives the writer a model of its own, and `artifacts.effort: low` a shorter thought.

## Where the figures come from

The writer names the held lists and figures it needs (`branches` is `{q1.rows}`), and its script reads them as `data.branches`. It has five things to work with:

| In the script | Gives |
|---|---|
| `data.<name>` | the rows of a list, or the value of a figure |
| `show(value, "branches.fines")` | the value as readers see it: £1,820.50, 6.2%, 02 Apr 2009. The same rules as in answers |
| `sum(rows, "branches.fines")` | the total of a column. It refuses what can't be added up, such as a share |
| `label("branches.fines")` | what the column is called |
| `bars(rows, "branches.branch", "branches.fines")` | a bar for each row, drawn by keystone, so its length is always right |

**A figure typed into the page is refused.** That is not guessed from the code. The page is opened three times: with its own data and with two altered copies, in which every figure is another one. A number that stays the same each time did not come from the data. Years, a row's number, 0 and 1 are let through. In a long column of worked-out shares a few are the same by chance, so there a number counts as typed only when at least half of its column stays. Without a browser only the page's texts are checked, not what its script writes.

**A list its source cut short is refused**, for a page that adds up would look as if it had everything.

## What is checked before a person gets it

1. The code is read: names that were not declared, columns that don't exist, tags that are never closed, anything that would load or send something.
2. The size: 3 MB with its data, or `config: {max_bytes: …}`.
3. The page is opened, and its fields and buttons are used. An error, an empty page, or "NaN" on it goes back to the writer with the line it happened in.

What is wrong goes back `artifacts.attempts` times (3). The writer then sends only the lines that change. A page that never works is not handed over; the agent is told why.

## Show it in your app

The server gives an address that opens one page for a short time:

```js
const made = `/threads/${thread}/artifacts/${id}`;
const {url} = await (await fetch(`${made}/page`, {method: "POST", headers})).json();
frame.src = url;       // <iframe sandbox="allow-scripts">, or a new tab
```

| Route | What it does |
|---|---|
| `POST /threads/{id}/artifacts/{artifact}/page` | an address of the page, `{url, expires_at}`. Only the chat's owner gets one |
| `GET /pages/{address}` | the page. No sign-in is asked for, as a frame can't send one: whoever has the address sees the page until it ends |
| `POST /threads/{id}/artifacts/{artifact}/data` | the page's data as of now |

Ask for a new address each time you show the page. `GET /capabilities` has `apps`.

### Newer data

The page can't ask for anything, so your client does it, and hands the answer over:

```js
const newer = await (await fetch(`${made}/data`, {method: "POST", headers})).json();
frame.contentWindow.postMessage(newer, "*");
```

The data is read with the same calls of the same tools, as the signed-in person and without a model. What they may no longer read is refused (`409`, `page.not_read`), and so is what code can't read again by itself, such as an attached file. The page is drawn anew, so a choice made in it is lost.

### Settings

```yaml
server:
  cors_origins: [https://desk.example.org]     # these may show pages in a frame
  pages:
    url: https://pages.example.org             # another host for pages; see below
    seconds: 120                               # how long an address works
    key: env:PAGES_KEY                         # needed with several servers; 32 characters or more
```

**Use a host of its own in production.** Let a second name, such as `pages.example.org`, lead to the same server and set `pages.url`. Pages are then shown there and nowhere else. Let your proxy pass only `/pages/` on that name. The page is walled in without it too, but with it a fault in a browser would still not put the page beside your people's sign-ins. Make it another registered domain if you can.

## Why it is safe to open

Whoever writes the page is a model that may have read a hostile text. So nothing trusts the page:

- It has no origin. It sees no cookies, no storage and nothing of the page around it.
- It can load and send nothing: no request, picture, font, frame, form, window, download or call. `Content-Security-Policy` says so, in the headers and in the file.
- Only the scripts that were in it when it was made can run, by their hashes. A name in the data that holds `<script>` is only text.
- Browsers that know `Connection-Allowlist` (Chrome from 152 on) connect to nothing at all for it.
- Newer data is taken only from the page around it, never from the app itself.

Each way out has a test in a real browser, beside a page without these walls that does get out: `tests/unit/computer/test_pages_docker.py`.

**What is left:**

- A page that is opened from a disk or from a mail, or in a browser that doesn't know `Connection-Allowlist`, can still make the browser look up the *name* of another host. A few characters could leave in such a name. No request follows. With the server's headers in Chrome this is closed. Firefox and Safari were not tested.
- An app can send messages to the page that frames it. Your client must not act on messages from the frame.
- An app can show anything, also something that looks like a sign-in. It can't send what is typed. Show it so that people see it is an app somebody made.
- An app can keep one browser tab busy.
- Nobody but the owner sees the page. In a [shared chat](shares.md) it is a file like any other.

## Your own

- **A kind that builds on ours**: another guide for the writer, or a fixed look.

  ```python
  from keystone.artifacts.apps import AppKind

  class Lookup(AppKind):
      name = "lookup"
      about = "a page to look one thing up"
      guide = AppKind.guide + "\nStart with one search field."
  ```

  ```yaml
  artifacts:
    kinds:
      lookup: {import: "my.pkg:Lookup", config: {max_bytes: 500000}}
  ```

  It gets the checks, the trial and the server's routes of `app`.
- **A kind of your own from the start**: any [`ArtifactKind`](artifacts.md#a-kind-of-your-own). A field typed `Code` holds program text, in which braces are no references. `tried(spec, material)` may use what was made and send it back.
- **Another browser**: `browser: {impl: my.pkg:Browser}`, with `async def open(self, pages: Sequence[str]) -> list[Seen]`. Open pages where nothing else is: they are not to be trusted.
- **Pages from elsewhere**: a tool that calls `deliver(ctx, "Plan", {"plan.html": page})` hands over any file. The server gives it as a download, not as a page.
