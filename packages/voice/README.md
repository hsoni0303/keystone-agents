# keystone-voice

Hears what people say, reads answers aloud as a person would say them, and holds live calls that can be interrupted.
It works by itself, or as the voice of [keystone-agents](../../README.md).

```python
from keystone.voice import Voice

voice = Voice(config={"languages": ["en"]})
said = voice.words("Harbour lent **41,208 books** on 3 May 2026, [up 4.5%](https://example.org).")
print(said.text)
```

Name your speech servers to hear and to speak:

```python
voice = Voice(config={
    "stt": {"base_url": "http://localhost:8001/v1", "model": "whisper-1"},
    "tts": {"base_url": "http://localhost:8002/v1", "model": "tts-1", "voice": "ada"},
})
heard = await voice.hear(recording)               # heard.text, heard.language
async for sound in voice.read(voice.words(answer)):
    ...                                           # a WAV file, a piece at a time
```

- `provider: openai` is any server with OpenAI's routes for speech, `qwen` is Qwen3-ASR and Qwen3-TTS on vLLM. An
  engine of your own is a class with `hear`, or with `speak`, `voices` and `rate`.
- Tables, code and addresses stay on the screen; figures, dates and units are said in words.
- `Call` holds a live call: a `Line` brings the sound and a `Work` answers the questions.

Every setting is in [the voice guide](../../documentation/voice.md). Apache-2.0.
