"""What a call says by itself, for each language. A language without lines hears none: silence is better than a sentence
in a foreign one."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import Field, ValidationInfo, field_validator

from keystone.core.display import DEFAULT_DISPLAY, Display
from keystone.core.strict import Strict
from keystone.core.words import filled, phrase


def _said(when: str) -> Any:
    return Field(default="", description=when)


def _one_of(when: str) -> Any:
    return Field(default_factory=list, description=when)


FILLED = {"asking": ("member",), "to_approve": ("yes", "no")}
"""What can be filled in, for the lines that have something."""


class CallLines(Strict):
    working: list[str] = _one_of("a question was heard and is worked on; one of these, a different one each time")
    still: list[str] = _one_of("the work goes on for long and nothing new can be told of it")
    asking: str = _said("a member of the team began to work; {member} is its label")
    stopped: str = _said("they had the work stopped")
    noted: str = _said("what they said goes to the agent that works")
    failed: str = _said("the question could not be answered; why stands in the chat")
    corrected: str = _said("the whole answer is another than what they heard of it so far")
    not_here: str = _said("something waits for them that is not decided by voice")
    typed: str = _said("the agent's browser needs something only they may type, such as a password")
    either: str = _said("between the last two options of a question: `or`")
    to_approve: str = _said("after an action was read out; {yes} and {no} are the first of `yes` and `no`")
    approved: str = _said("they approved it")
    refused: str = _said("they refused it")
    yes: list[str] = _one_of("the only words that approve an action, so none that slip out: `yes, do it`")
    no: list[str] = _one_of("words that refuse it; anything else leaves it for the chat")

    stop: list[str] = _one_of("words that stop the work or the voice, known without asking a model")
    listening: list[str] = _one_of("words of somebody who only listens; what is being said goes on")

    @field_validator(*FILLED)
    @classmethod
    def _can_be_filled(cls, own: str, info: ValidationInfo) -> str:
        return filled(own, *FILLED[str(info.field_name)])


LINES = {
    "en": CallLines(
        working=[phrase("One moment."), phrase("Let me look."), phrase("I'm on it."), phrase("Just a second.")],
        still=[phrase("Still working on it."), phrase("This takes a little longer."),
               phrase("Bear with me, I'm not done yet.")],
        asking=phrase("Now {member} is working on it."),
        stopped=phrase("All right, I've stopped."),
        noted=phrase("Okay, I'll take that into account."),
        failed=phrase("That didn't work. The chat says why."),
        corrected=phrase("Let me correct that."),
        not_here=phrase("Something waits for your decision. Please look at it in the chat."),
        typed=phrase("I need something only you may type, such as a password. Please type it in the chat."),
        either=phrase("or"),
        to_approve=phrase("To approve it, say: {yes}. To refuse it, say: {no}."),
        approved=phrase("Approved."),
        refused=phrase("Refused."),
        yes=["yes, do it", "yes, approve it", "yes, I approve", "I approve", "yes, go ahead and do it"],
        no=["no, don't", "no, don't do it", "no", "I refuse", "refuse it"],
        stop=["stop", "stop it", "stop please", "please stop", "never mind", "that's enough", "be quiet"],
        listening=["okay", "ok", "mm-hmm", "mm hum", "mhm", "uh-huh", "right", "thanks", "thank you", "I see"]),
    "de": CallLines(
        working=["Einen Moment.", "Ich sehe nach.", "Ich bin dran.", "Eine Sekunde."],
        still=["Ich arbeite noch daran.", "Das dauert etwas länger.", "Ich bin noch nicht fertig."],
        asking="Jetzt arbeitet {member} daran.",
        stopped="In Ordnung, ich habe aufgehört.",
        noted="Gut, das berücksichtige ich.",
        failed="Das hat nicht geklappt. Im Chat steht, warum.",
        corrected="Ich muss mich korrigieren.",
        not_here="Etwas wartet auf Ihre Entscheidung. Bitte sehen Sie im Chat nach.",
        typed="Ich brauche etwas, das nur Sie eingeben dürfen, etwa ein Passwort. Bitte geben Sie es im Chat ein.",
        either="oder",
        to_approve="Um zuzustimmen, sagen Sie: {yes}. Um abzulehnen, sagen Sie: {no}.",
        approved="Genehmigt.",
        refused="Abgelehnt.",
        yes=["ja, mach das", "ja, machen Sie das", "ja, ich stimme zu", "ich stimme zu", "ja, ich genehmige das"],
        no=["nein, nicht machen", "nein", "nein, lass das", "ich lehne ab", "nein, ich lehne ab"],
        stop=["stopp", "stop", "halt", "hör auf", "schon gut", "das reicht"],
        listening=["okay", "ok", "mhm", "aha", "danke", "verstehe", "alles klar"]),
    "fr": CallLines(
        working=["Un instant.", "Je regarde.", "Je m'en occupe.", "Une seconde."],
        still=["J'y travaille encore.", "Cela prend un peu plus de temps.", "Je n'ai pas encore fini."],
        asking="Maintenant, {member} y travaille.",
        stopped="D'accord, j'ai arrêté.",
        noted="D'accord, j'en tiens compte.",
        failed="Cela n'a pas marché. Le chat dit pourquoi.",
        corrected="Je me corrige.",
        not_here="Quelque chose attend votre décision. Regardez dans le chat, s'il vous plaît.",
        typed="Il me faut quelque chose que vous seul pouvez saisir, comme un mot de passe. Écrivez-le dans le chat.",
        either="ou",
        to_approve="Pour approuver, dites : {yes}. Pour refuser, dites : {no}.",
        approved="Approuvé.",
        refused="Refusé.",
        yes=["oui, fais-le", "oui, faites-le", "oui, j'approuve", "j'approuve"],
        no=["non, ne le fais pas", "non, ne le faites pas", "non", "je refuse", "non, je refuse"],
        stop=["stop", "arrête", "arrêtez", "ça suffit", "laisse tomber", "laissez tomber"],
        listening=["okay", "ok", "d'accord", "hum hum", "merci", "je vois"]),
    "es": CallLines(
        working=["Un momento.", "Déjame ver.", "Estoy en ello.", "Un segundo."],
        still=["Sigo trabajando en ello.", "Esto tarda un poco más.", "Todavía no he terminado."],
        asking="Ahora {member} está trabajando en ello.",
        stopped="De acuerdo, he parado.",
        noted="De acuerdo, lo tendré en cuenta.",
        failed="No ha funcionado. En el chat se dice por qué.",
        corrected="Permítame corregirlo.",
        not_here="Algo espera su decisión. Por favor, mírelo en el chat.",
        typed="Necesito algo que solo usted puede escribir, como una contraseña. Escríbalo en el chat, por favor.",
        either="o",
        to_approve="Para aprobarlo, diga: {yes}. Para rechazarlo, diga: {no}.",
        approved="Aprobado.",
        refused="Rechazado.",
        yes=["sí, hazlo", "sí, hágalo", "sí, lo apruebo", "lo apruebo"],
        no=["no, no lo hagas", "no, no lo haga", "no", "lo rechazo", "no, lo rechazo"],
        stop=["para", "pare", "basta", "alto", "déjalo", "déjelo"],
        listening=["okay", "ok", "vale", "ajá", "gracias", "entiendo"]),
}


def _short(code: str) -> str:
    """The language alone, as `de` of `de-AT`."""
    return code.replace("_", "-").partition("-")[0]


def _said_by(display: Display) -> dict[str, Any]:
    """Our English lines that the project says its own way, in its own language."""
    english, said = LINES["en"], dict[str, Any]()
    for name in CallLines.model_fields:
        line = getattr(english, name)
        own = [display.words[one] for one in ([line] if isinstance(line, str) else line) if one in display.words]
        if own:
            said[name] = own[0] if isinstance(line, str) else own
    return said


def lines_of(language: str, own: Mapping[str, CallLines], display: Display = DEFAULT_DISPLAY) -> CallLines:
    """The lines for a language: the project's own, each in the place of ours; none for a language nobody wrote any
    for. In the project's language, `display.words` counts too."""
    code = language if language in own or language in LINES else _short(language)
    lines = LINES.get(code, CallLines()).model_dump()
    if _short(display.locale) == _short(code):
        lines |= _said_by(display)
    if (theirs := own.get(code)) is not None:
        lines |= {name: getattr(theirs, name) for name in theirs.model_fields_set}
    return CallLines.model_validate(lines)
