# Which model for what

keystone uses more than one kind of model. Only the first is needed; each other one switches on a feature. All of them are open models that you host yourself, or any server that speaks the same routes.

| For | Kind of model | Tested with | Where it is set |
|---|---|---|---|
| Agents: answers, tools, checks by a model, naming chats, making agents | a chat model that calls tools | `qwen3.8-flash-next` | `models:` |
| Hearing: dictation and calls | speech to text | Qwen3-ASR (`qwen3-asr`) | `voice.stt` |
| Speaking: reading aloud and calls | text to speech | Qwen3-TTS (`qwen3-tts-base`) | `voice.tts` |

Nothing was tested with Claude, GPT or other closed models.

```yaml
models:
  main: {model: qwen3.8-flash-next, base_url: http://localhost:8000/v1, api_key: none}
voice:
  stt: {provider: qwen, base_url: http://localhost:8001/v1, model: qwen3-asr}
  tts: {provider: qwen, base_url: http://localhost:8002/v1, model: qwen3-tts-base, voices: voices}
```

Each part has its own address, so they may run on one machine or on three. Without `voice:` there is no microphone, no reading aloud and no calls; the rest works as before.

## The chat model

- **It must call tools reliably.** With vLLM that needs `--enable-auto-tool-choice` and the parser of the model ([Getting started](getting-started.md)).
- **It needs room.** A project with many tools sends 20,000 tokens and more with each call, before anybody has said much.
- **Smaller ones err more.** Checks send a wrong figure back, but they don't make a weak model plan well. On our hard questions `qwen3-coder-next` and `qwen3-30b-fp8` had 6 of 27 right alone, and 17 and 11 with a stronger model to advise them ([the measurement](bounds-and-aim.md#is-it-worth-it)).
- `Qwen/Qwen3-32B` in our examples stands for "a model you have": write the name of yours.

You can give agents different models: name several under `models:` and set `model:` where an agent should have another than `default_model`.

## The speech models

We use Qwen for both. `provider: qwen` is written for Qwen3-ASR and Qwen3-TTS on vLLM; `provider: openai` speaks to any server with OpenAI's speech routes. The times in [Live calls](live-calls.md#how-soon) were measured with these two on 2026-12-23. The latest calls, on 2026-12-26, heard with Qwen3-ASR and spoke with a stand-in, because no Qwen3-TTS was running for us that day.

Qwen3-TTS speaks with a voice you give it as a short clip. keystone ships none: see [Voices](voice.md#voices).
