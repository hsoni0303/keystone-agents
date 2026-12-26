# Voice

People can ask aloud and have the answer read to them. Speech is turned into text, that text is an ordinary question, and what is read aloud is the start of the **checked** answer. The models are open ones that you host, or any server with OpenAI's routes for speech; we use Qwen for both ([which model for what](models.md)).

```bash
pip install "keystone-agents[voice,server]"
```

## Try it

`examples/library` has it. It needs a server with a model that hears and one that speaks, and a voice:

```yaml
voice:
  stt: {provider: qwen, base_url: http://localhost:8001/v1, model: qwen3-asr}
  tts: {provider: qwen, base_url: http://localhost:8002/v1, model: qwen3-tts-base, voices: voices}
```

1. The client records, and sends the recording as it is: `POST /speech/transcribe`, with its media type. It gets `{"text": "Which branch lent the most?", "language": "en"}`. The recording is kept nowhere.
2. It shows the text and sends it as a question, as always, with one thing more: `"forwardedProps": {"spoken": true}`.
3. When the answer is there, `GET /threads/{id}/messages/last/speech?short=true` reads its opening aloud. The full answer is in the chat.

In Python:

```python
from keystone.voice import Voice

voice = Voice(ks)                                      # uses the `voice:` section; or Voice(ks, {...})
heard = await voice.hear(recording, "audio/webm")
reply = await ks.ask(heard.text, context=voice.asked(ks.context(user)))
async for chunk in voice.read(voice.words(reply.text, short=True)):
    play(chunk)                                        # a WAV file, a piece at a time
```

Without a `voice:` section nothing changes, and none of its packages is needed. An empty `base_url` switches hearing or speaking off, for an environment that has no such server.

## How a spoken question differs

It is worked on and checked like any other: the same agents, tools, approvals and limits. Because somebody is waiting to hear it, three things can differ:

| | |
|---|---|
| The answer opens with a few short sentences that can be followed by ear, and has little after them | `voice.answers.sentences` (3) |
| In a call, each checked sentence is said while the next is written ([Live calls](live-calls.md#how-a-call-goes)) | `voice.answers.in_parts` (true) |
| Tools that take long can be left out | `voice.answers.tools_off: [make_artifact, data_task]` (none) |
| The models can think less | `voice.answers.effort: low` (as each agent says) |

**Think twice before `effort: low`.** The model needs `effort_params` that say what `low` means there. In our measurement with `examples/library`, simple questions took 6 seconds in place of 10 to 17. But some answers gave a right figure to the wrong thing, which no check finds: with thinking off, two of four answers about one branch gave it the figures of the whole library. We found none in the openings of eight such answers with full thinking.

All of this holds for the whole project and every agent of the team. A lead's `router:` keeps working as it is set: it sends a simple question straight to the right member, which saves the most time.

## What is read aloud

Never a second text by a model: it is the answer that was checked, or its first sentences.

- Tables, code, sources and links stay on the screen. The response says so in the header `X-Speech-More: true`.
- **Figures are said as a person would say them, in the answer's language**: `$4.2M` is "four point two million US dollars", `-3.5%` "minus three point five percent", `03 Feb 2026` "February 3, 2026", `10–12 days` "10 to 12 days". Nothing is rounded anew. Long numbers and decimals are written out in words, because voices often misread `1,234,567`.
- If the answer says that it is not fully checked, that is read too, also with `short`.
- The language is worked out from the answer, among `voice.languages`. That is English alone until you name others: a model that may hear any language takes a short word for one of another.

## Voices

For `provider: qwen`, `voices` is a folder with a folder for each voice:

```
voices/ada/clip.wav       some 5 to 15 seconds of one person speaking (or .mp3, .flac, .ogg)
voices/ada/clip.txt       exactly what is said in it
voices/ada/ATTRIBUTION    whose voice it is, and by what right you use it
```

keystone ships no voices. Use only recordings you may use: public domain or CC0, CC BY with its credit, or somebody who agreed. `GET /speech` lists the voices with their attribution, for a client to show.

- **Give each language a voice that speaks it**: `voice: {en: ada, fr: claire}`. A voice reads other languages too, but makes more mistakes.
- **Try a clip before you use it.** Some clips lead to readings that ramble. keystone notices one that runs far too long and makes it again, up to twice, which costs seconds. Have a few sentences read and heard back:

```python
sound = b"".join([c async for c in voice.read(voice.words("The branch lent 4,213 books."), voice="ada")])
print((await voice.hear(sound)).text)
```

## Names and words

Names are what a machine gets wrong first. The terms of the pack's glossary are given to the model that hears, and so is `voice.terms`:

```yaml
voice:
  terms: [Piranesi, Persuasion, Hill Road]
```

At most 300 are used. `provider: qwen` and OpenAI's own models take them.

## Providers

| `provider` | For |
|---|---|
| `openai` | any server with `/v1/audio/transcriptions` and `/v1/audio/speech` |
| `qwen` | Qwen3-ASR and Qwen3-TTS on vLLM: hears several allowed languages, knows when nobody spoke, and speaks with voices from clips |
| a name you registered, or `{impl: my.pkg:Ears}` | your own |

Your own is a class with one or both of these:

```python
class Ears:
    async def hear(self, audio, media_type, *, languages=(), terms=()) -> Heard: ...

class Mouth:
    voices = {"ada": "our own recording"}
    rate = 24_000
    def speak(self, text, *, voice=None, language=None, format="pcm") -> AsyncIterator[bytes]: ...
```

`Voice(ks, stt=Ears(), tts=Mouth())` uses them directly.

A wav clip that was recorded faintly is brought up to a normal loudness before a voice is made from it: a voice is as loud as its clip. It also gets half a second of quiet at its end, or sentences would begin with that quiet. Other formats are used as they are.

## Over HTTP

| Route | What it does |
|---|---|
| `GET /speech` | whether it hears and speaks, the languages, the voices and whose they are |
| `POST /speech/transcribe?language=` | a recording as the body: wav, mp3, ogg, webm, m4a, aac or flac. `{"text", "language"}`; the text is empty when nobody spoke |
| `GET /threads/{id}/messages/{message_id}/speech` | an answer read aloud; `last` is the newest. `short`, `voice`, `language`, `format` (`wav`, `pcm`, `opus`, `mp3`, `flac`, as far as the server makes them) |

WAV comes as it is made, so it can be played from the first sentence on. Only answers of the caller's own chats are read aloud, never a text the client sends.

A client that hears by itself, in the browser say, only sets `forwardedProps.spoken`. If people can speak into an answer there, it also sends `forwardedProps.interrupted` with the part they had heard (empty: nothing); the agent then doesn't take for granted that they know the rest. In Python: `voice.asked(ctx, interrupted="Old Town lent the")`.

## Settings

| Setting | Default | What it does |
|---|---|---|
| `voice.stt`, `voice.tts` | none | the servers: `provider`, `base_url`, `model`, `api_key`, `timeout_seconds`, `options` (more fields of each request) |
| `voice.tts.voices`, `voice.tts.voice` | –, the first | the voices there are, and the one used when none is asked for, or one for each language |
| `voice.languages` | any | languages people speak here, as codes |
| `voice.terms` | – | names and words to expect |
| `voice.answers` | 3 sentences | how a spoken question is answered |
| `voice.max_bytes`, `voice.max_chars` | 10 MB, 20,000 | size of a recording, length of a text read aloud |

`features.voice: false` switches it off. `feature_roles: {voice: [staff]}` keeps it to a role.

## Not there yet

A wake word, and telling speakers apart. Talking with an agent live, and speaking into its answer, is in [Live calls](live-calls.md).
