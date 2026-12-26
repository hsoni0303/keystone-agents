"""What is heard of an answer and of a question, and what is heard of the person."""

import io
import json
import wave
from array import array
from math import pi, sin
from typing import Any

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk
from langchain_core.tools import tool

from keystone.agents import Keystone
from keystone.core.results import InMemoryResultStore, Results
from keystone.core.sentences import sentences
from keystone.core.specparts import CheckMode
from keystone.core.specs import Worker
from keystone.core.state import IN_PARTS, SAID
from keystone.models.scripted import ScriptedChatModel
from keystone.verify.leaving_out import without_refused
from keystone.verify.parts import Parts
from keystone.verify.plain import REFUSED
from keystone.verify.protocols import CheckContext
from keystone.verify.schemas import Answer, Claim
from keystone.verify.verifier import verify
from keystone.voice.audio import as_clip
from keystone.voice.calls.activity import Loudness
from keystone.voice.calls.call import Call
from keystone.voice.calls.mouth import Saying
from keystone.voice.calls.parts import Waiting
from keystone.voice.calls.turns import Turns
from keystone.voice.config import VoiceConfig
from keystone.voice.voice import Voice
from keystone.voice.words import pieces, same_said, spoken

SERVER = {"provider": "openai", "base_url": "http://127.0.0.1:1/v1", "model": "voice", "voices": ["one"]}


def test_what_stands_under_an_answer_is_not_read_aloud() -> None:
    said = spoken("The old pier is open.\n\n_Figures cover: 1 May to 7 May._\n\n_Data as of 23 Dec 2026._")
    assert said.sentences == ("The old pier is open.",)


@pytest.mark.parametrize(("question", "pieces"), [
    ("Which branch, Harbour or Hill?", ["Which branch, Harbour or Hill?"]),
    ("Which branch?", ["Which branch?", "Harbour or Hill?"])])
async def test_options_are_said_once(question: str, pieces: list[str]) -> None:
    class Quiet:
        going = False

        async def show(self, kind: str, **fields: Any) -> None:
            pass

    keystone = Keystone([Worker(name="desk", description="d")], models={"main": ScriptedChatModel()})
    call = Call(Voice(keystone, VoiceConfig.model_validate({"calls": {}, "tts": SERVER})), Quiet(), Quiet())  # type: ignore[arg-type]
    said: list[list[str]] = []
    call.mouth.say = lambda kind, words, language: said.append(list(words))  # type: ignore[method-assign, assignment, return-value]
    await call._asked(Waiting(id="w", question=question, options=("Harbour", "Hill")))
    assert said == [pieces]


def test_a_short_word_is_heard_and_a_click_is_not() -> None:
    class Hears:
        samples = 320  # 20 ms

        def heard(self, moment: bytes) -> float:
            return float(moment[0])

    def began(moments: int) -> bool:
        sound = b"\1" * 640 * moments + bytes(640 * 20)
        return "began" in list(Turns(Hears()).feed(sound))

    assert began(7)
    assert not began(4)


def test_a_stop_with_one_short_vowel_is_heard() -> None:
    class Hears:
        samples = 320

        def heard(self, moment: bytes) -> float:
            return moment[0] / 100

    sounds = [40] * 6 + [55] * 4 + [40] * 2 + [0] * 20
    assert "began" in list(Turns(Hears()).feed(b"".join(bytes([one]) * 640 for one in sounds)))


def test_a_steady_hum_becomes_the_room_and_a_voice_over_it_is_heard() -> None:
    def tone(pitch: int, loud: float, seconds: float) -> bytes:
        return array("h", (int(loud * sin(2 * pi * pitch * i / 16000)) for i in range(int(16000 * seconds)))).tobytes()

    turns = Turns(Loudness())
    assert list(turns.feed(tone(200, 300, 3))) == []
    assert "began" in list(turns.feed(tone(150, 9000, 0.4)))


def test_a_day_is_said_once_and_never_cut() -> None:
    said = spoken("The first act begins at 2027-02-12 18:00, the second at 2027-02-12 20:30.").text
    assert said == "The first act begins at February 12, 2027 18:00, the second at 20:30."
    assert pieces(spoken("The harbour opens on Friday 2027-02-12 and closes later."), soon=True)[0].endswith("later.")


@pytest.mark.parametrize(("said", "meant"), [("Stop.", "stop"), ("Mm hum.", "aside"), ("Stop on Friday?", None)])
def test_stop_and_a_hum_are_known_without_a_model(said: str, meant: str | None) -> None:
    keystone = Keystone([Worker(name="desk", description="d")], models={"main": ScriptedChatModel()})
    call = Call(Voice(keystone, VoiceConfig.model_validate({"calls": {}, "tts": SERVER})), None, None)  # type: ignore[arg-type]
    assert call._known(said) == meant


def test_a_clip_for_a_voice_ends_in_quiet() -> None:
    made = io.BytesIO()
    with wave.open(made, "wb") as file:
        file.setparams((1, 2, 8000, 0, "NONE", ""))
        file.writeframes(b"\x00\x20" * 800)
    with wave.open(io.BytesIO(as_clip(made.getvalue()))) as file:
        assert file.getnframes() == 800 + 4000
        assert file.readframes(4800)[-8000:] == bytes(8000)


async def test_a_message_that_sent_an_answer_back_is_never_part_of_one() -> None:
    model = ScriptedChatModel(script=[f"The pier is open.\n{REFUSED}: write the whole answer again."])
    keystone = Keystone([Worker(name="desk", description="d", report="text")], models={"main": model})
    assert (await keystone.ask("Is the pier open?")).text == "The pier is open."


async def _written(text: str, tool: str | None, refused: str = "", said: list[str] | None = None) -> list[str]:
    """What goes out of an answer while it is written, a few letters at a time."""
    out: list[str] = []
    parts = Parts(tool, lambda one: None if refused and refused in one else one, [] if said is None else said,
                  out.append)
    await parts.on_chat_model_start()
    for at in range(0, len(text), 3):
        piece = text[at:at + 3]
        message = AIMessageChunk(content=piece) if tool is None else AIMessageChunk(content="", tool_call_chunks=[
            {"name": tool if at == 0 else None, "args": piece, "id": "1" if at == 0 else None, "index": 0}])
        await parts.on_llm_new_token("", chunk=ChatGenerationChunk(message=message))
    return out


async def test_a_sentence_goes_out_when_the_next_begins_and_a_refused_one_holds_back_the_rest() -> None:
    handed_in = json.dumps({"summary": "Dr. Lee sold {p1.n}. \"Good\" is the word. All of it is gone. More.",
                            "claims": []})
    whole = ["Dr. Lee sold {p1.n}.", "\"Good\" is the word.", "All of it is gone.", "More."]
    assert await _written(handed_in, "submit_answer") == whole
    assert await _written(handed_in, "submit_answer", refused="All of") == whole[:2]


async def test_what_a_model_says_before_it_looks_does_not_go_out() -> None:
    assert await _written("Let me look. I will be quick. ", None) == []
    assert await _written("We did well. It sold {p1.n}. More came", None) == ["We did well.", "It sold {p1.n}."]


async def test_a_second_draft_goes_on_where_the_first_was_heard() -> None:
    said = ["It sold {p1.n}."]
    draft = json.dumps({"summary": "It sold {p1.n}. The rest is new. End."})
    assert await _written(draft, "submit_answer", said=said) == ["The rest is new.", "End."]
    other = json.dumps({"summary": "It lost {p1.n}. The rest is new. End."})
    assert await _written(other, "submit_answer", said=["It sold {p1.n}."]) == []


@pytest.mark.parametrize(("whole", "after"), [
    ("The pier is open. It closes at nine.", [["It closes at nine."]]),
    ("The pier is closed. It opens at nine.",
     [["Let me correct that."], ["The pier is closed.", "It opens at nine."]])])
async def test_a_call_says_the_rest_or_corrects_itself(whole: str, after: list[list[str]]) -> None:
    class Line:
        async def show(self, kind: str, **fields: Any) -> None:
            pass

    keystone = Keystone([Worker(name="desk", description="d")], models={"main": ScriptedChatModel()})
    config = VoiceConfig.model_validate({"calls": {}, "tts": SERVER})
    call = Call(Voice(keystone, config), Line(), Line())  # type: ignore[arg-type]
    said: list[list[str]] = []

    def say(kind: Any, words: Any, language: str) -> Saying:
        said.append([one for piece in words for one in sentences(piece)])
        return Saying(kind, words, language, spoken=len(words))

    call.mouth.say = say  # type: ignore[method-assign, assignment]
    call._part("The pier is open.")
    await call._answer(whole)
    assert said == [["The pier is open."], *after]


class Streams(ScriptedChatModel):
    """Writes its replies a few letters at a time."""

    streaming: bool = False

    async def _astream(self, messages: list[Any], stop: Any = None, run_manager: Any = None, **_: Any) -> Any:
        message = self._next(messages)
        if message.tool_calls:
            yield ChatGenerationChunk(message=AIMessageChunk(content="", tool_call_chunks=[
                {"name": c["name"], "args": json.dumps(c["args"]), "id": c["id"], "index": i}
                for i, c in enumerate(message.tool_calls)]))
            return
        text = str(message.content)
        for at in range(0, len(text), 4):
            yield ChatGenerationChunk(message=AIMessageChunk(content=text[at:at + 4]))


async def test_checked_sentences_are_heard_and_the_writer_of_a_refused_draft_is_told_so() -> None:
    @tool
    def pier() -> dict[str, int]:
        """How many people are on the pier."""
        return {"people": 12}

    model = Streams(streaming=True, script=[
        AIMessage(content="", tool_calls=[{"name": "pier", "args": {}, "id": "1"}]),
        "On the pier are {p1.people} people. In all there were 41 today. Bye.",
        "On the pier are {p1.people} people. That is all."])
    keystone = Keystone([Worker(name="desk", description="d", report="text", tools=[pier])], models={"main": model})
    context = keystone.context("ana")
    context.services[IN_PARTS] = True
    answer = await keystone.ask("Who is on the pier?", context=context)
    assert context.services[SAID] == ["On the pier are 12 people."]
    assert answer.text.startswith("On the pier are 12 people. That is all.")
    assert 'have heard this of it: "On the pier are 12 people."' in str(model.seen[-1][-1].content)


def test_titles_are_not_read_in_a_short_answer() -> None:
    answer = ("The pier is open.\n\n**Hours**\n\n| day | open |\n|---|---|\n| Monday | nine |\n\n"
              "**Not covered**\n- The boats.")
    assert spoken(answer, most=3).sentences == ("The pier is open.", "The boats.")
    assert "Hours." in spoken(answer).sentences
    assert spoken("**Twelve people**", most=3).sentences == ("Twelve people.",)


@pytest.mark.parametrize(("now", "same"), [
    ("On Sunday afternoon there are two acts, at 13:30.", True),
    ("On Sunday afternoon there are three acts, at 13:30.", False),
    ("On Sunday afternoon there are acts, at 13:30.", False)])
def test_a_sentence_that_only_lost_a_date_needs_no_correction(now: str, same: bool) -> None:
    assert same_said("On Sunday afternoon Sunday there are two acts, at February 14, 2027 13:30.", now) is same


def test_a_sentence_somebody_heard_stays_with_its_doubt_beside_it() -> None:
    held = Results(InMemoryResultStore())
    held.add("query", {"rows": [{"act": "Ode", "day": "Friday"}, {"act": "Sea", "day": "Sunday"}]})
    claim = Claim(relation="count", figures=["2"], says="Two acts play on Friday", rows="{q1.rows.day}",
                  rows_are="same", than="Friday")
    answer = Answer(summary="Two acts play on Friday. Entry is free.", claims=[claim])
    ctx = CheckContext(results=held)
    modes: dict[str, CheckMode] = {"claims": "send_back"}
    refused = verify(answer, ctx, modes).refused
    gone, _, went = without_refused(answer, refused, ctx, modes)
    assert "Two acts" not in str(gone)
    assert went == 1
    kept, doubts, went = without_refused(answer, refused, ctx, modes, heard=["Two acts play on Friday."])
    assert kept == answer
    assert doubts
    assert went == 0
