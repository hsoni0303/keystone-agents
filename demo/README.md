# The festival office

One project that uses most of what Keystone has: the office of Harbour Lights, a made-up city festival. An assistant
knows the tickets, the programme, the volunteers, the budget and the letters of twelve stall holders. It hands the
letters to helpers, uses a browser, makes files, and asks before it confirms a stall. All figures are invented.

## Start it

You need Python 3.12 or newer and a chat model that calls tools. From the root of this repository:

```bash
pip install -e packages/core -e packages/verify -e packages/voice -e packages/computer -e "packages/agents[server,artifacts]"
```

Say which model to use. Any OpenAI-compatible address will do:

```bash
export KEYSTONE_MODEL_BASE_URL=http://localhost:8000/v1 KEYSTONE_MODEL_API_KEY=none KEYSTONE_MODEL=qwen3.8-flash-next
```

```bash
keystone serve -p demo --port 8100
```

For the page, start [keystone-frontend](https://github.com/hsoni0303/keystone-frontend) beside it with this `.env.local`:

```bash
VITE_KEYSTONE_SERVER=http://localhost:8100
VITE_KEYSTONE_USER=ana
VITE_KEYSTONE_NAME=Harbour Lights
```

Or ask from the command line: `keystone ask -p demo "How are ticket sales going?"`

## What to try

| Ask | What it shows |
|---|---|
| How are ticket sales going? | An answer whose figures come from the tools, never from the model |
| Read every stall application: who has no valid insurance, and how much power do all twelve stalls need together? | Twelve letters, a helper for each, six at a time. Four stalls have none: The Paper Lantern, Wool & Wave, Pierogi Pals and Bubble Works. All twelve need 48 kW |
| Confirm the stall Dal Street. | Nothing happens before your yes |
| Make a chart of the tickets sold for each day. | A chart; ask for a PDF report, a spreadsheet or a small web app too |
| Tell me every morning how many Saturday tickets are left. | A job that runs without you, once you agree |
| Look up on Wikipedia when the first Glastonbury Festival was. | The agent's own browser, which you can watch and take over |

| Look into the stall applications for long. Do it in a chat of its own. | Work beside your chat. The assistant tells you when it has ended, or when it needs an answer |
| Make me an agent that watches the budget. | An agent of your own, with the tools you leave it. Try it before you keep it |
| Save the volunteers of each team as a file in my folder. | Files that you and your agents share |
| Remember that I want prices in euros. | What is kept of you stands under Memory, and one click takes it back |

While it works, ask the next question, add a word to the running one, or stop a single helper.

## What needs more

- **The browser, and trying small web apps before you get them:** Docker or Podman, then once `keystone computer build`
  (about 2 GB).
- **Speaking instead of typing:** a server for `qwen3-asr`, in `KEYSTONE_SPEECH_BASE_URL` and `KEYSTONE_SPEECH_API_KEY`.
- **Keeping chats after a restart:** a Postgres address in `KEYSTONE_DATABASE_URL`.

Without them the rest works. The settings are in [`keystone.yaml`](keystone.yaml), the tools in
[`festival_tools`](festival_tools/__init__.py), and the letters in
[`applications.json`](festival_tools/applications.json).

With another model than Qwen on vLLM, take `effort_params` out of `keystone.yaml`.
