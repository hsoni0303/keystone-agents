# Live calls

A person talks with the agents, hears the answer, and can speak into it. What they say is an ordinary question in one of their chats: the same agents, checks, approvals and limits. The full answer is in the chat; what they hear is its opening.

```bash
pip install "keystone-agents[voice,server]"
```

No package is needed beyond those two extras.

## Switch it on

Calls are off until you ask for them. They need a model that hears and one that speaks ([Voice](voice.md)):

```yaml
voice:
  stt: {provider: qwen, base_url: http://localhost:8001/v1, model: qwen3-asr}
  tts: {provider: qwen, base_url: http://localhost:8002/v1, model: qwen3-tts-base, voices: voices}
  languages: [en, de]        # what people speak here; the first is the one a call begins in
  calls: {}
```

`GET /capabilities` says whether the caller may call, and why not. `features.calls: false` switches calls off, `feature_roles: {calls: [staff]}` keeps them to a role.

## What a client does

1. `POST /calls`, signed in as for any other route. All fields are optional: `{"thread_id": "t", "agent": "librarian", "language": "en", "voice": "ada"}`. Without a `thread_id` the call is in a new chat. It gets:

   ```json
   {"ticket": "…", "holds_seconds": 60, "path": "/calls/line", "thread_id": "t", "agent": "librarian",
    "sends": {"format": "pcm_s16le", "rate": 16000, "channels": 1},
    "plays": {"format": "pcm_s16le", "rate": 24000, "channels": 1}}
   ```

2. It opens a WebSocket to `path` and sends `{"type": "start", "ticket": "…"}` as its first message.
3. It sends what the microphone hears as binary messages, all the time, also while the person is quiet and while it plays. 20 to 100 ms in each is a good size; 64,000 bytes is the most.
4. It plays the binary messages that come, and shows what the text messages say.
5. On `hush` it throws away all sound it has not played yet. This is what makes an interruption feel immediate.

A small client in Python, without the sound card:

```python
import asyncio, json
import httpx
from websockets.asyncio.client import connect

async def call(server: str, headers: dict, microphone, loudspeaker) -> None:
    async with httpx.AsyncClient(base_url=server, headers=headers) as web:
        there = (await web.post("/calls", json={})).raise_for_status().json()
    async with connect(server.replace("http", "ws", 1) + there["path"], compression=None) as line:
        await line.send(json.dumps({"type": "start", "ticket": there["ticket"]}))

        async def speak() -> None:
            async for sound in microphone:             # 16-bit samples, 16,000 a second
                await line.send(sound)

        speaking = asyncio.create_task(speak())
        async for message in line:
            if isinstance(message, bytes):
                loudspeaker.play(message)
            elif json.loads(message)["type"] == "hush":
                loudspeaker.clear()
        speaking.cancel()
```

In a browser, ask for the microphone with `echoCancellation: true`. The call also copes with a loudspeaker that comes back into the microphone: it learns how loud, and takes only what is louder for a person. The first time it hears itself it stops for a moment. And with a loud echo a person must speak up to interrupt.

### What the server says

| `type` | With it | Means |
|---|---|---|
| `ready` | `thread_id`, `agent`, `language`, `plays` | it listens |
| `state` | `state`: `listening`, `hearing`, `thinking`, `speaking` | for a picture of what goes on |
| `heard` | `text`, `final` | what the person said so far, and, with `final`, all of it |
| `saying` | `kind` (`line`, `answer`, `question`), `text`, `after` | the sound of this comes next. `after`: seconds since they were done speaking, with the first piece |
| `said` | `kind`, `text`, `whole` | it is over; `text` is as far as it was heard |
| `hush` | | throw away what was not played |
| `answer` | `text`, `more` | the whole checked answer, and whether there is more in it than is read aloud |
| `waits` | `id`, `action`, `by_voice` | the chat waits for the person. Not `by_voice`: show it |
| `error` | `code`, `reason`, `fix` | something went wrong; the call goes on |
| `ended` | `why` | `hung_up`, `quiet`, `time`, `another` (they began a new call), `signed_out`, `stopping` (the server restarts: call again), `failed` |

The client may send `{"type": "hush"}` (be silent, keep working) and `{"type": "end"}`. What the agents do meanwhile is in the chat's own event stream, as for any question.

## How a call goes

- **They are done when they are quiet for `pause_seconds` (0.7).** What they said is written down at every pause, so it is there at once when the pause turns out to be the end.
- **They hear at once that they were heard**, by a short line that was made before the call. After ten seconds of work they hear what goes on, then seldom, and never the same line twice in a row.
- **A sentence is spoken as soon as it is checked**, while the rest of the answer is still written (`voice.answers.in_parts`). Early goes only what can be checked by itself: its references, figures, names and dates. A sentence that compares ("the most", "fewer than") waits for the whole answer, and so does everything after it. So does an answer in plain text until a sentence cites something that was read, and every answer that a grader looks at first. When a draft is sent back, its writer is told what was heard already.
- **It corrects itself** when the whole answer says something else than what they heard: "Let me correct that.", then the whole opening. Not for a date or a doubled word that is gone. A sentence they heard is not left out later because a claim about it could not be confirmed: the answer on the screen then says that it is not fully checked.
- **Titles of tables and lists are not read out**, and a day that was said is not said again before the next time of that day.
- **When they speak, the call is silent at once.** If no words come of it (a cough, a door), it goes on where it was, from the word it broke off in. The same if it hears its own voice, or a "mm-hmm". It stops for nothing only once in each answer: after that it waits for words. Else what was not said is forgotten, and the agent is told how much of its last answer they heard.
- **What they say while agents work** is looked at by a model, in one short step:

  | They mean | Then | They hear |
  |---|---|---|
  | stop | the run is stopped | "All right, I've stopped." |
  | something else instead | the run is stopped, the new question is asked | "Let me look." |
  | something to add, or the rest of their sentence | it goes to the working agent, as a message on the screen would | "Okay, I'll take that into account." |
  | nothing | nothing | nothing |

  The words of the lines `stop` and `listening` ("stop", "never mind"; "okay", "thanks") are known without that model. When the model is not sure or does not answer within six seconds, it counts as something to add. If the agent could not read it any more, it is asked as the next question. So nothing they say is lost, with one exception: one to three words that the call itself is just saying are taken for its echo. A loudspeaker's echo is often written down wrongly ("I'm on it" comes back as "I'm all"), so the model is also told what the call was saying while they spoke.
- **It doesn't answer itself.** Where a loudspeaker's sound gets back into the microphone, the call compares its wave with what it just played, before there are words. In the first three seconds of speaking, while a device still learns to cancel its echo, it listens 0.3 seconds longer before it falls silent for somebody. Use the browser's echo cancelling all the same (`echoCancellation: true`).
- **What begins on their screen is heard too**: a question typed in the same chat is answered in the call.

## Approvals and questions

- **A question of an agent** is read out with its options, unless the question names them already, and answered in their own words.
- **An action is not approved by voice** unless you say so with `voice.calls.approvals: true`. Even then only with one of the agreed phrases ("yes, do it"), once the whole action was read out, with every value it would run with. "Yes", "okay", or the right words said before it was read to its end, change nothing: the action stays in the chat, and the call says so.
- An action goes to the screen without being read out when it can't be told by ear: a link, a table, long text, several actions at once.
- **Passwords and codes** are never asked for or taken by voice.

## The lines

The call says very little by itself, and every line is a setting. There are some for English, German, French and Spanish. In any other language it says none until you write them. In the project's own language, `words` in the pack's `display.yaml` counts too. `yes` and `no` must be given here: only exact words approve.

```yaml
voice:
  calls:
    lines:
      en: {working: [On it., One moment.]}             # in place of ours; the other lines stay
      nl:
        working: [Een ogenblik.]
        still: [Ik ben nog bezig., Het duurt iets langer.]
        stopped: Goed, ik ben gestopt.
        failed: Dat is niet gelukt. In de chat staat waarom.
```

| Line | When |
|---|---|
| `working` | a question was heard; one of them |
| `still`, `asking` | agents still work; `asking` names the member at work: `{member}` |
| `stopped`, `noted`, `failed` | the run was stopped, a message was taken, something went wrong |
| `corrected` | the whole answer is another than what was heard of it |
| `stop`, `listening` | not said but heard: words that stop it, and words of somebody who only listens |
| `not_here`, `typed` | something waits on the screen: a decision, a password |
| `to_approve` with `{yes}` and `{no}`; `yes`, `no`; `approved`, `refused` | approving by voice. Without `yes` and `to_approve` in a language, nothing is approved aloud in it |
| `either` | the word before the last option: "or" |

## Settings

| `voice.calls.` | Default | What it does |
|---|---|---|
| `pause_seconds` | 0.7 | quiet that ends what they say. Less answers sooner and cuts people off more often, see below |
| `activity` | `loudness` | what hears that somebody speaks |
| `turn_end` | always `pause_seconds` | what decides how long to wait at each pause |
| `tell_after_seconds` | 10 | quiet work after which they are told what goes on; each time half as long again |
| `model` | the default model | says what is meant by words spoken while agents work. A small one does |
| `approvals` | false | see above |
| `lines` | ours | see above |
| `agents` | each that people can ask | who can be called; another is refused (`403 call.not_this_agent`) |
| `most` | 1 | calls one person may have; a new one ends the oldest |
| `most_minutes`, `quiet_minutes` | 30, 5 | the longest call, and how long nobody may speak in one |
| `ticket_seconds` | 60 | how long a ticket holds |

## How soon

Measured on 36 spoken questions in English, German, French and Spanish, sent at the speed they were spoken over a WebSocket on the same machine, with Qwen3-ASR and Qwen3-TTS on a shared server (2026-12-23):

| From | To | Half of them within | 95 % within |
|---|---|---|---|
| the end of what they say | the first sound of a line | 0.9 s | 1.1 s |
| the answer, checked | its first sound | 1.1 s | 2.4 s |
| the end of what they say | the first sound of the answer | 9.2 s | 21 s |

That was before sentences were spoken while the rest is written. What this brings, measured on eight spoken questions to a demo project with `qwen3.8-flash-next` thinking as usual, four calls at a time, each once (2026-12-26): in four of them the voice had its first sentence 2.1 to 4.5 seconds before the whole answer was checked. In the other four it gained less than 0.1 seconds. The voice was a stand-in that takes 0.3 seconds, so the times above were not measured again.

The last row is mostly the time your agents take. When somebody spoke into an answer, the call was silent 0.13 to 0.23 s after they began (three calls). A slow network adds its own delay to all of these.

What `pause_seconds` costs, measured on 212 recordings of people reading in five languages (FLEURS), in a quiet room:

| Seconds | Cut off in the middle | Waits after the last word (half of them) |
|---|---|---|
| 0.5 | 15 % | 0.5 s |
| 0.6 | 5 % | 0.6 s |
| **0.7** | **2 %** | **0.7 s** |
| 0.8 | 1 % | 0.8 s |
| 1.0 | 0.5 % | 1.0 s |

People who think while they speak pause longer than people who read: try 1.0 for them. When somebody is cut off, the rest of their sentence reaches the working agent, so little is lost.

## Another ear, another end of a turn

Ours needs no package and no model file: it looks for the loudness and pitch of a voice above that of the room. It is made for a person near a microphone. In a loud room (a vacuum cleaner, music, other people talking) a trained model is better. Give your own class, by import path:

```yaml
voice:
  calls:
    activity: {impl: "my_ears:Silero"}
    turn_end: {impl: "my_ears:SmartTurn"}
```

```python
import asyncio


class Silero:                                    # https://github.com/snakers4/silero-vad (MIT)
    samples = 512                                # how many it wants at once

    def __init__(self) -> None:                  # one for each call: it remembers what it heard
        from silero_vad import load_silero_vad
        self.model = load_silero_vad(onnx=True)

    def heard(self, moment: bytes) -> float:     # 16-bit samples, 16,000 a second; how sure it is of a voice, 0 to 1
        import torch
        sound = torch.frombuffer(bytearray(moment), dtype=torch.int16).float() / 32768
        return self.model(sound, 16_000).item()


class SmartTurn:                                 # https://github.com/pipecat-ai/smart-turn (BSD-2)
    async def pause(self, sound: bytes, text: str) -> float:
        """Asked at each pause with the turn so far: how many seconds of quiet end it."""
        done = await asyncio.to_thread(self.predict, sound)     # your call of its ONNX file
        return 0.3 if done > 0.5 else 2.0
```

These two are written from the makers' pages and were **not run** here.

## Another transport

The call knows nothing of WebSockets. It talks to a `Line`, four methods that you can write for WebRTC or a telephone:

```python
class Line(Protocol):
    def sound(self) -> AsyncIterator[bytes | Literal["hush"] | None]: ...   # 16,000 samples a second; None each half second without
    async def play(self, sound: bytes) -> None: ...                         # `voice.tts.rate` samples a second
    async def hush(self) -> None: ...                                       # throw away what was not played
    async def show(self, what: str, **facts) -> None: ...                   # the messages of the table above
```

Give it to the server's calls with a ticket. Sign-in, limits, the chat and everything else stay as they are:

```python
why = await app.state.calls.take(ticket, line)     # returns when the call is over
```

With [Pipecat](https://docs.pipecat.ai) a line is a processor between its two ends. That brings WebRTC, with echo cancelling and networks that lose packets, and telephones:

```python
class PipecatLine(FrameProcessor):
    def __init__(self, rate: int) -> None:
        super().__init__()
        self.rate, self.heard = rate, asyncio.Queue()

    async def process_frame(self, frame, direction) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, InputAudioRawFrame):
            self.heard.put_nowait(frame.audio)
            return
        if isinstance(frame, EndFrame | CancelFrame):
            self.heard.put_nowait(b"")
        await self.push_frame(frame, direction)

    async def sound(self):
        while True:
            try:
                sound = await asyncio.wait_for(self.heard.get(), 0.5)
            except TimeoutError:
                yield None
                continue
            if not sound:
                return
            yield sound

    async def play(self, sound: bytes) -> None:
        await self.push_frame(OutputAudioRawFrame(sound, self.rate, 1))

    async def hush(self) -> None:
        await self.push_frame(InterruptionFrame())

    async def show(self, what: str, **facts) -> None:
        await self.push_frame(OutputTransportMessageFrame({"type": what, **facts}))

pipeline = Pipeline([transport.input(), line, transport.output()])      # audio in at 16,000 a second
```

Also written from its documentation and **not run** here: Pipecat asked for an older `protobuf` than this library when we looked, so give it a process of its own.

To use a call without this server, `keystone.voice.Call(voice, line, work, person=…)` takes the answering side as a protocol too (`keystone.voice.Work`).

## Safe by default

- **A ticket and no token in the address.** Only a signed-in person gets one. It works once, for a minute, and only its hash is kept. Browsers can't send headers with a WebSocket, and addresses end up in logs, so it goes in the first message.
- **The page must be yours.** A browser says from which page it calls. It must be the server's own host or one of `server.cors_origins`. Apps that are no browser say nothing and are let in by their ticket.
- **The person is looked up again for each question.** Who signed out, or lost the role, asks nothing more.
- **Bounds:** the size of a message, more sound than real time, the length of a call, quiet, and calls per person, across all servers with a database.
- **Sound is in memory only**, for as long as it is needed. It is not stored and not logged. What was said is a question in the chat, like one that was typed.
- **Several servers:** a call lives on the server it is connected to. If your sign-in gives tokens and its provider has no `again`, the WebSocket must reach the server that gave the ticket, because tokens are never written down.
- Behind a proxy, let it pass WebSockets on `/calls/line` and don't have it cut quiet connections before a minute.

## What it is not

- It does not tell speakers apart: whoever is near the microphone is heard as the caller.
- It has no wake word.
- One language at a time. It follows theirs from sentence to sentence.
- An action's fixed words ("would run with") are English in every language, as on the screen.
