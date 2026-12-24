"""The `chat_apps:` section of keystone.yaml."""

from __future__ import annotations

from typing import Any

from pydantic import Field, SecretStr, ValidationInfo, field_validator

from keystone.core.display import Display
from keystone.core.plugins import ImplSpec
from keystone.core.strict import Strict
from keystone.core.words import filled, phrase, places


class AppConfig(Strict):
    """One bot."""

    kind: str | ImplSpec | None = Field(default=None, description=(
        "`telegram`, a kind you registered, or `{impl: pkg.mod:Class}` (default: the name it stands under)"))
    token: SecretStr | None = Field(default=None, description="the bot's token (empty: this app is off)")
    webhook: str | None = Field(default=None, description=(
        "this server's public https address, for the app to send messages to; without it the server fetches them"))
    api_url: str | None = Field(default=None, description="another server of the app's API")
    agent: str | None = Field(default=None, description="the agent that answers there (default: the first one served)")


def _said(when: str, words: str) -> Any:
    return Field(default=phrase(words), description=when)


class Words(Strict):
    """What the bot says by itself. Put your own in the language of your people; what you leave out is said as
    `display.words` has it."""

    hello: str = _said("an account that isn't linked writes",
        "I don't know whose account this is. Get a code where you are signed in, under chat apps, and send it to "
        "me.")
    confirm: str = _said("a code arrives, before anything is linked",
        "This links your account {account} here to {person}. Your messages are then answered as theirs, with what "
        "they may see. Go on only if you asked for this code yourself just now.")
    link: str = _said("the button that links", "Link")
    leave_it: str = _said("the button that doesn't", "Leave it")
    left: str = _said("they chose not to link", "Nothing was linked.")
    linked: str = _said("the account is linked",
        "Linked to {person}. Ask me anything. /new starts a new chat, /help says what else there is.")
    wrong_code: str = _said("a code is unknown, used or too old",
        "This code doesn't hold. Codes work once and for a few minutes: get a new one.")
    too_many: str = _said("an account sent `wrong_codes` in an hour", "Too many wrong codes. Try again in an hour.")
    unlinked: str = _said("the link has ended",
        "This account is no longer linked. Your chats stay where you are signed in.")
    help: str = _said("`/help`, or nothing to work on",
        "/new starts a new chat\n/stop stops what I work on\n/unlink ends the link to your account\n\nWrite while "
        "I work, and I take it into account. You can send files and voice messages too.")
    new: str = _said("`/new`", "A new chat. What is it about?")
    stopped: str = _said("`/stop` stopped something", "Stopped.")
    nothing_runs: str = _said("`/stop` found nothing to stop", "Nothing is being worked on.")
    signed_out: str = _said("the sign-in doesn't know the person any more",
        "You need to sign in again: do so in your browser, get a new code there, and send it to me.")
    private_only: str = _said("the bot was added to a group, which it leaves", "I answer in private chats only.")
    noted: str = _said("a message reached the agent while it works", "Noted, I take it into account.")
    busy: str = _said("a message could not reach the agent while it works",
        "I am still working. Send it again when I am done, or stop me with /stop.")
    unread: str = _said("a run failed before a message was read",
        "I had not read this yet: {text}\n\nSend it again if it still matters.")
    approve: str = _said("the button that approves an action", "Approve")
    refuse: str = _said("the button that refuses it", "Refuse")
    approve_all: str = _said("the same for several actions at once", "Approve all {count}")
    refuse_all: str = _said("the same for several", "Refuse all")
    approved: str = _said("after the button", "Approved")
    refused: str = _said("after the button", "Refused")
    waits_for_yes: str = _said("under an action that waits for approval",
        "This waits for you. Only the button approves it; what you write refuses it and says why.")
    waits_elsewhere: str = _said("an action waits and `approvals` is false",
        "Something waits for your approval. Look at it where you are signed in.")
    secret: str = _said("the computer's browser needs a password or a code, which is never taken here",
        "{site} asks for something only you may type, such as a password. Never write it here, I could read it. "
        "Type it where you are signed in, then press the button.")
    answered_already: str = _said("a button of something that no longer waits", "That was answered already.")
    no_model: str = _said("the agent's models are all down", "I can't answer right now. Try again shortly.")
    failed: str = _said("something went wrong", "That didn't work: {reason}")
    unexpected: str = _said("the reason, where only the log has it", "the server's log says why")
    not_heard: str = _said("a voice message without speech", "I heard nobody speak. Try again, or write it.")
    no_voice: str = _said("a voice message, where `voice.stt` isn't set",
        "I can't listen to voice messages here. Write it, please.")
    heard: str = _said("what a voice message said (`show_heard`)", "I heard: {text}")
    no_files: str = _said("a file, where the agent reads none", "I can't read files here.")
    attached: str = _said("files without a word: what the person is taken to have said", "I attached {names}.")
    file_there: str = _said("a file that is too large for the app",
        "{title} is too large to send here. You find it in this chat where you are signed in.")

    @field_validator("*")
    @classmethod
    def _can_be_filled(cls, own: str, info: ValidationInfo) -> str:
        known = places(cls.model_fields[str(info.field_name)].default)
        return filled(own, *known) if known else own

    def said(self, display: Display) -> Words:
        """These, with the project's `display.words` where nothing is set here."""
        return self.model_copy(update={
            name: display.say(getattr(self, name)) for name in type(self).model_fields.keys() - self.model_fields_set})


class ChatAppsConfig(Strict):

    apps: dict[str, AppConfig] = Field(default_factory=dict, description="the chat apps people may write from, by name")
    code_minutes: float = Field(default=10, gt=0, description="how long a code to link an account holds")
    wrong_codes: int = Field(default=5, ge=1, description="wrong codes an account may send in an hour")
    approvals: bool = Field(default=True, description=(
        "whether a person may approve an action in the chat app; false: they are sent to where they are signed in"))
    show_heard: bool = Field(default=True, description="write back what was heard of a voice message")
    speak: bool = Field(default=True, description=(
        "answer a voice message with one too, beside the text, where `voice.tts` is set"))
    words: Words = Field(default_factory=Words, description="what the bot says by itself, in your words")
