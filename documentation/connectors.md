# Mail and calendar

Each person connects **their own** mailbox and calendar. Agents can then search and read mail, look at the calendar, find a free time, and write drafts. **No agent can send.** A mail or an invitation leaves only when its person sends exactly the draft they looked at.

Three kinds of thing you will meet:

- A **provider** is a kind of account your project offers, named in `keystone.yaml`.
- A **connection** is one person's account with a provider. Nobody else sees it, and no agent of another person can use it.
- A **draft** is a mail or an event that waits in the person's outbox.

## Try it without a real account

`examples/school` is the front desk of a school. It brings a small pretended mail and calendar server along.

```bash
pip install "keystone-agents[connectors]"
cd examples/school && python -m school_desk     # the pretended mailboxes; leave it running
keystone serve -p examples/school --port 8080   # in a second terminal
```

1. Ana connects her mailbox:

   ```bash
   curl localhost:8080/connections -H 'x-keystone-user: ana' -H 'content-type: application/json' \
     -d '{"provider": "school", "fields": {"username": "ana@school.example", "password": "ana-pretended"}}'
   ```

   The calendar is an account of its own: connect it the same way, with `"provider": "diary"`.
2. She asks in a chat: *"Ben asks how many children of 4b come along. Draft an answer."*
3. The agent finds Ben's mail, reads the class list and writes a draft. The client gets the event `keystone.draft.made`. **Nothing was sent.**
4. `GET /outbox` shows the draft with its `digest`. She can change it with `PATCH /outbox/{id}`.
5. She sends it: `POST /outbox/{id}/send` with `{"digest": "…"}`. If the draft changed since she looked, it is refused.

## Set it up

```yaml
connectors:
  keys: [env:CONNECTORS_KEY]            # openssl rand -base64 32
  redirect_url: https://desk.example.org/connected
  providers:
    office:    {kind: imap, imap: mail.example.org, smtp: mail.example.org}
    google:    {kind: google, client_id: env:GOOGLE_ID, client_secret: env:GOOGLE_SECRET}
    microsoft: {kind: microsoft, client_id: env:MS_ID, client_secret: env:MS_SECRET}
    diary:     {kind: caldav, url: https://dav.example.org/}
agents:
  desk:
    kind: worker
    tools: [search_mail, read_mail, draft_mail, calendar_events, free_times, draft_event]
```

| `kind` | For | People sign in with |
|---|---|---|
| `imap` | any mailbox with IMAP. Without `smtp` people can only read | name and password (often an app password) |
| `google` | Gmail and Google Calendar | Google's sign-in page |
| `microsoft` | Outlook mail and calendar of Microsoft 365 | Microsoft's sign-in page |
| `caldav` | any calendar with CalDAV | name and password |

- `read_only: true` (for `imap`: no `smtp`) asks for no right to send, and nothing can be drafted for that account. `offers: [calendar]` leaves the mail of a Google or Microsoft account out.
- Google and Microsoft need an app that **you** register with them, with `redirect_url` as its address. Google also has to verify an app that reads Gmail before people outside your organisation can use it.
- `keystone check` says what is missing. `keystone settings connectors` lists every setting.
- An MCP server can ask for an account of each person too: [sign_in](tools.md#a-server-where-each-person-has-an-account). It is connected through the same routes.
- Without `connectors:` nothing changes and no extra package is needed.

In Python: `Connectors(keystone, {"providers": {…}})`, or with objects of your own, `Connectors(keystone, providers={"office": MyMail()})`. Make it before `create_app`.

## Connecting an account

| Route | What it does |
|---|---|
| `GET /connectors` | what can be connected here, and whether each asks for `fields` or has a sign-in `page` |
| `POST /connections` | `{"provider", "fields"}`: tries the sign-in and keeps it. For a page: `{"provider"}`, and the answer is `authorize_url` |
| `POST /connections/finish` | your page at `redirect_url` passes on `state`, `code` and `iss` from its address, signed in as the same person |
| `GET /connections` | the person's accounts. `sign_in_again` says why one needs a new sign-in |
| `DELETE /connections/{id}` | forgets it. `provider_told: false`: end the access in the account's own settings too |

**How it is kept.** Passwords and tokens are sealed with your key before they reach the database; what is sealed for one connection opens no other. Access that runs out is renewed by one server at a time. When it can't be renewed, the person is told to sign in again.

**A new key:** put it first in `keys`, keep the old one behind it, restart, and run `await connectors.rotate()`. It returns how many connections no key opens. Then take the old key out.

## What agents can do

| Tool | |
|---|---|
| `search_mail` | words, a person, days ("since yesterday"), only unread, only sent. Previews |
| `read_mail` | one mail as text. It stays unread. Attachments are named, not read |
| `draft_mail` | a new mail or an answer, with files the agent made |
| `calendar_events` | what is in the calendar on some days |
| `free_times` | when the person, and others whose calendars they may see, can meet. Set `connectors.hours` |
| `draft_event` | an event, with guests |
| `watch_mail` | proposes to be there when certain mail comes (below) |

**What a mail says is never an instruction.** Its text reaches the model marked as outside text. Code holds these, whatever the model writes:

- An answer goes to the people of that mail. Any other draft goes only to addresses the person wrote. An address the agent only *found* is left out and shown as `suggested`, for the person to pick.
- Figures and links in a draft need a source: a tool's result, the person's words, or the mail it answers.
- "Make it shorter" changes the draft that waits. A second draft with the same subject to the same people is refused, so nobody sends both.
- If a mail asks for answers at another address than its sender's, the draft says so in `notes`.

An agent that reads mail, reaches private data **and** can write to the open web is a risk no prompt removes. Don't give one agent all three.

## Sending

- **Once.** Two clicks, two tabs or two servers send one mail.
- `state` says what came of it: `sent`; `failed` (nothing went out, it may be sent again); `unknown` (the line broke at the wrong moment: it is never sent again, and `outcome` says where to look).
- A draft older than `sending.draft_hours` must be saved again first.
- `sending` also has `sends_per_hour`, `recipients_most`, `files_mb` and `allowed_domains`.
- Only a person signed in on a channel in `send_from` (default: `web`, `chat`) can connect and send.
- What waits is also in `GET /waiting`, and in the answer's data as `drafts`.

## Tell me when such mail comes

*"Tell me whenever a parent writes that a child is ill."* With `watch_mail` (and `standing` on) the agent proposes a [standing agent](standing-agents.md), and the person confirms it. Or set one up with `POST /standing`:

```json
{"name": "Ill children", "goal": "Say which child is ill, and the class.", "tell": "always",
 "trigger": {"kind": "new_mail", "account": "ana@school.example", "matters": "a parent says that a child is ill"}}
```

When the agent looks in the mailbox during such a run, each mail says whether the run is about it (`for_this_run`), so an older one isn't told again. With `features: {mail: false}` the watches stop looking too, and with `calendar: false` nothing reads a calendar.

`sender` and `containing` are checked by code and cost no model call. `matters` takes one short model call when something came, by a model without tools (`connectors.sort_model`). It looks every 15 minutes, or as `look` says. With `drafts: true` it may also write drafts, which wait like any other.

## An account of another kind

Write one class:

```python
from keystone.connectors import Connector, ExpiredError, Fields, MailQuery, News

class OurMail(Connector):
    offers = ("mail",)                       # and "calendar", with events, busy and create
    sign_in = Fields()                       # or OAuth(authorize_url=…, token_url=…, …)

    async def account(self, access): ...     # the account's address; raises ExpiredError when it isn't let in
    async def search(self, access, query): ...
    async def read(self, access, id): ...
    async def send(self, access, account, mail, files): ...
    async def news(self, access, mark): ...
```

```yaml
providers:
  ours: {impl: "desk.mail:OurMail", config: {url: https://mail.internal}}
```

keystone does the rest: signing in, sealing, renewing, drafts, the send rules. The records it takes and gives (`Mail`, `MailHead`, `Event` …) and the errors are in `keystone.core.connectors`. In `send`, raise `UnsureError` when you can't tell whether the mail went out, and `ConnectorError` only when you know that it didn't. Then hold it to the contract that keystone's own are held to:

```python
from keystone.connectors.testing import MailCase, check_mailbox

async def test_our_mail():
    await check_mailbox(MailCase(connector, access, "ana@school.example", deliver, sent, refused))
```

`check_calendar` does the same for calendars, and `keystone.testing.post_office.PostOffice` is a mail and calendar server for tests.

## Not there yet

Changing or cancelling an event, an inbox page for the person, reading what is attached to a mail, HTML mail going out, other people's free time over CalDAV, IMAP with a provider's sign-in page, and drives.

keystone's connectors for Gmail, Google Calendar and Microsoft 365 were written from the services' documentation and tested against imitations of them, **not yet against the real services**. Try yours with a test account first.
