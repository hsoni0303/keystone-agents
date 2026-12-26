"""What a draft is held to, from its first word until it is gone.

An agent writes drafts. A draft goes out only when its person says so, for exactly the words and people they saw
(`Draft.digest`), and once: `claimed` and `settled` are the only way from a draft to something sent."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import timedelta
from typing import Any, Literal

from pydantic import Field

from keystone.core.connectors import ConnectorError, Content, Draft, MailContent, address_of, unique
from keystone.core.results import utcnow
from keystone.core.strict import Strict


class SendLimits(Strict):
    """What sending is held to."""

    sends_per_hour: int = Field(default=30, ge=1, description="mails and invitations a person may send in an hour")
    recipients_most: int = Field(default=20, ge=1, description="people one draft may go to")
    files_mb: float = Field(default=3, gt=0, description=(
        "megabytes the files of one mail may have together; Microsoft 365 takes about 2 this way, whatever is set "
        "here"))
    allowed_domains: list[str] = Field(default_factory=list, description=(
        "domains that may be written to; none: all of them"))
    draft_hours: int = Field(default=72, ge=1, description=(
        "a draft older than this is looked over and saved again before it goes"))


def checked(content: Content, limits: SendLimits) -> None:
    people = content.people
    for person in people:
        address_of(person)
    if len(people) > limits.recipients_most:
        raise ConnectorError(f"it would go to {len(people)} people; {limits.recipients_most} is the most")
    allowed = {d.casefold() for d in limits.allowed_domains}
    if isinstance(content, MailContent) and sum(a.size for a in content.attachments) > limits.files_mb * 1_000_000:
        raise ConnectorError(f"its files are larger than {limits.files_mb:g} MB together", fix="take some out")
    outside = [p for p in people if allowed and p.rpartition("@")[2].casefold() not in allowed]
    if outside:
        raise ConnectorError(f"{', '.join(outside)}: only {', '.join(sorted(allowed))} may be written to")


def rewritten(draft: Draft, content: Content, notes: Iterable[str], suggested: Iterable[str], limits: SendLimits
              ) -> Draft:
    """As an agent writes it anew. What its person picked stays known; what they see changes, so its digest does."""
    if draft.now not in ("draft", "failed"):
        raise ConnectorError(f"this draft is {draft.now} and can't be changed", fix="draft a new one")
    checked(content, limits)
    return draft.model_copy(update={
        "content": content, "known": unique((*draft.known, *content.people)), "notes": tuple(notes), "state": "draft",
        "suggested": unique(suggested), "outcome": None, "changed_at": utcnow()})


def edited(draft: Draft, changes: dict[str, Any], limits: SendLimits) -> Draft:
    """As its person changes it. Whom they put in, they picked; saving it without a change says it is still right."""
    if draft.now not in ("draft", "failed"):
        raise ConnectorError(f"this draft is {draft.now} and can't be changed")
    content = type(draft.content).model_validate(draft.content.model_dump() | changes)
    checked(content, limits)
    return draft.model_copy(update={"content": content, "known": unique((*draft.known, *content.people)),
                                    "state": "draft", "outcome": None, "changed_at": utcnow()})


def claimed(draft: Draft, digest: str, limits: SendLimits, sent_lately: int) -> Draft:
    """Taken for sending, by whoever comes first. Everything that could stop it is asked before."""
    if draft.now not in ("draft", "failed"):
        said = {"sent": "it was sent already", "sending": "it is being sent", "discarded": "it was discarded",
                "unknown": "whether it went out is not known, so it isn't sent again"}[draft.now]
        raise ConnectorError(said, fix="look in the account itself" if draft.now == "unknown" else None)
    if digest != draft.digest:
        raise ConnectorError("the draft has changed since it was shown", fix="look at it as it is now, then send it")
    if utcnow() - draft.changed_at > timedelta(hours=limits.draft_hours):
        raise ConnectorError(f"the draft is older than {limits.draft_hours} hours", fix="look it over and save it")
    if isinstance(draft.content, MailContent) and not draft.content.people:
        raise ConnectorError("it goes to nobody yet", fix="say whom it is for")
    known = {k.casefold() for k in draft.known}
    if unknown := [p for p in draft.content.people if p.casefold() not in known]:
        raise ConnectorError(f"nobody named or picked {', '.join(unknown)}", fix="put them in yourself")
    checked(draft.content, limits)
    if sent_lately >= limits.sends_per_hour:
        raise ConnectorError(f"{sent_lately} went out in the last hour, which is the most", fix="send it later")
    return draft.model_copy(update={"state": "sending", "outcome": None, "claimed_at": utcnow()})


def settled(draft: Draft, state: Literal["sent", "failed", "unknown"], outcome: str | None = None) -> Draft:
    """How a send ended."""
    return draft.model_copy(update={"state": state, "outcome": outcome, "changed_at": utcnow()})


def discarded(draft: Draft) -> Draft:
    if draft.now in ("sent", "sending"):
        raise ConnectorError("it is being sent" if draft.now == "sending" else "it was sent already")
    return draft.model_copy(update={"state": "discarded", "changed_at": utcnow()})
