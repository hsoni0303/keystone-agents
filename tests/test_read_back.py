"""What a search in a held text brings: enough around each place to read the sentence it stands in."""

from keystone.context.offload import read_back_value
from keystone.core.holding import hold
from keystone.core.run import RunContext

PAGE = """- text: Michael Eavis
- text: hosted the first festival, then called the
- link: Pilton Festival
- text: ", after seeing an open-air"
- text: concert.""" + "\n- link: other" * 40 + "\n- text: The festival rested in 2012."


def found(text: str, search: str) -> str:
    ctx = RunContext()
    page = hold(ctx, {"url": "https://example.com/a", "text": text}, outside=True).id
    value, why_not = read_back_value(page, ctx, search=search)
    assert why_not is None
    return str(value.get("text", ""))


def test_a_sentence_that_links_break_is_brought_whole() -> None:
    brought = found(PAGE, "Pilton Festival")
    assert "Michael Eavis" in brought
    assert "concert." in brought
    assert "2012" not in brought


def test_words_that_stand_on_lines_beside_each_other_are_found() -> None:
    assert "Pilton Festival" in found(PAGE, "Michael Eavis hosted")
    assert found(PAGE, "Michael Eavis 2012") == ""


def test_a_file_without_line_ends_brings_what_stands_around() -> None:
    brought = found("a " * 5000 + "the pier is open" + " b" * 5000, "pier")
    assert "the pier is open" in brought
    assert len(brought) < 1500


def test_lines_of_a_text_can_be_read_by_their_number() -> None:
    ctx = RunContext()
    page = hold(ctx, {"text": PAGE}, outside=True).id
    assert read_back_value(page, ctx, rows="1:3")[0]["text"].startswith("- text: hosted")


def test_a_word_that_stands_everywhere_says_how_often() -> None:
    assert "more places" in found("\n".join(["it is open"] + ["-"] * 9) + "\n" + "\n".join(["open"] * 50), "open")
