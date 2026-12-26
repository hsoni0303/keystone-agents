# Chat apps

People can talk to your agents from a chat app. Telegram is there; others are a class of your own. It is the same person, with the same chats, rights, checks and limits as where they are signed in. What they ask in the app is in their list of chats too.

("Channel" means something else in keystone: a topic in the workspace. See [channels](channels.md).)

```bash
pip install "keystone-agents[chat-apps,server]"
```

## Try it

1. In Telegram, write to `@BotFather`, send `/newbot`, and keep the token it gives you.
2. Name it in the project (`examples/library` has this):

```yaml
chat_apps:
  apps:
    telegram: {token: env:KEYSTONE_TELEGRAM_TOKEN}
storage: {url: env:KEYSTONE_DATABASE_URL}     # without a database the links are gone when the process ends
```

3. `keystone serve`. The server fetches the messages itself, so it works behind a firewall and on a laptop.
4. Signed in as yourself, get a code: `POST /chat-apps/telegram/code` gives `{"code": "K7…", "address": "https://t.me/your_bot?start=K7…", "until": …}`. Open the address, or send the code to the bot.
5. The bot says whose account it would link and asks. Press **Link**, and ask it anything.

## What works there

| A person | What happens |
|---|---|
| writes | it is a question in their current chat |
| writes while the agent works | the agent takes it into account. If it came too late, it is the next question |
| sends a file | it is attached to the chat, if the agent reads files. Several sent together are one question |
| sends a voice message | it writes back what it heard, answers in text, and reads the opening aloud, if `voice:` is set ([guide](voice.md)) |
| is asked something | the options are buttons; words of their own work too |
| has to approve an action | see below |
| `/new`, `/stop`, `/unlink`, `/help` | a new chat, stop the work, end the link, what there is |

Long answers come in several messages, cut between paragraphs. Files the agent made come with the answer.

It answers in **private chats only**. Added to a group, it says so and leaves: the others there are not the person it knows.

## Approvals

The bot shows the action with all its details and two buttons. **Only the button approves.** Writing "yes" does not: whatever they write refuses the action and tells the agent why. A button approves the one action it was shown under, once, and only for the person it was shown to. It still does after `/new`, in the chat it belongs to.

If approving should need more than an unlocked phone, set `chat_apps.approvals: false`. The bot then says that something waits, and they decide where they are signed in.

## Whose account it is

- The code has 12 characters, works once, for `code_minutes` (10). Only its hash is kept. After `wrong_codes` (5) wrong ones in an hour, sent or in a button press, an account is not listened to.
- The bot names the person before it links, because somebody may have been talked into sending a stranger's code.
- One person has one account in each app, and an account belongs to one person. Linking again moves it.
- `GET /chat-apps` shows the link where they are signed in, `DELETE /chat-apps/{name}` ends it, and the bot tells the account so.
- **Sign-in with tokens**: a token is never kept, so your auth provider needs `again(person)`, which says who that is now, or `None` when they may no longer come in. Without it no code is given. It is asked at every message, so somebody who left is out at once, and changed roles count at once. With header sign-in and no `again`, the roles are those from the day of linking.
- **No password in a chat.** When the agent's browser needs a password or a code, the bot doesn't take it: the person types it where they are signed in, then presses the button.
- Linking and unlinking are written to the log with the app and the person's hashed id, at level `info`.

## Webhook

With `webhook: https://agents.example.com` Telegram sends the messages to `POST /chat-apps/telegram/updates` instead of being asked for them. It must reach that route from outside. Each request carries a secret made from the token; others are refused with 403.

Several servers with one database: one at a time fetches the messages, and another goes on when it stops, after two minutes at most. A message that is delivered twice is asked once.

## Words

What the bot says by itself is in English, or as `words` in the pack's `display.yaml` has it. Put your own under `words`, as many as you like. A line with a place in braces that isn't filled in is refused at the start:

```yaml
chat_apps:
  words:
    hello: "Bitte zuerst anmelden und dort einen Code holen."
    approve: "Ja, machen"
```

`keystone settings chat_apps` lists all of them, with when each is said. The commands keep their names.

## Another app

A class with the methods of `keystone.chat_apps.ChatApp`: fetch or receive messages, send text with buttons, files and voice messages. Linking, approvals and chats are done for you.

```yaml
chat_apps:
  apps:
    teamchat: {kind: {impl: my.pkg:TeamChat, config: {room: desk}}}
```

or `ChatApps(ks, apps={"teamchat": TeamChat()})` before `create_app(ks)`. The links can be kept elsewhere: `ChatApps(ks, store=MyStore())`.

## Settings

| Setting | Default | What it does |
|---|---|---|
| `apps.<name>.kind` | the name | `telegram`, a registered name, or your class |
| `apps.<name>.token` | – | the bot's token; empty: this app is off |
| `apps.<name>.webhook` | – | this server's public address; without it messages are fetched |
| `apps.<name>.agent` | the first served | who answers there |
| `apps.<name>.api_url` | Telegram's | a Bot API server of your own |
| `approvals` | `true` | actions can be approved there |
| `show_heard`, `speak` | `true` | write back what was heard; answer a voice message with one |
| `code_minutes`, `wrong_codes` | 10, 5 | how long a code holds, how many wrong ones |

`features.chat_apps: false` switches it off. `feature_roles: {chat_apps: [staff]}` keeps it to a role.

## Good to know

- Telegram bots are **not end-to-end encrypted**: what is asked and answered goes through Telegram's servers. Decide whether your answers may.
- Telegram gives a bot files of up to 20 MB and takes up to 50 MB.
- News of standing agents doesn't go to chat apps yet.
