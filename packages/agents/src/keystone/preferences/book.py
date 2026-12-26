"""The settings of people, and what a run makes of those of its person. Some are always there; a project adds its own.
What nobody set has its default; what no longer fits (the project changed) counts as not set."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from keystone.computer.config import OWN_CHOICES, OwnChoices
from keystone.core.addresses import host_of
from keystone.core.errors import KeystoneError
from keystone.core.principal import Principal
from keystone.core.project import settings_of
from keystone.core.quiet import checked_days, checked_hours
from keystone.core.run import RunContext
from keystone.core.standing.schedule import zone
from keystone.core.state import add_own_words
from keystone.core.weekdays import WEEKDAYS
from keystone.preferences.config import OwnField, PreferencesConfig
from keystone.storage import LastingPreferences, PreferencesHere, PreferenceStore
from keystone.storage.shared import StoreInUse

if TYPE_CHECKING:
    from keystone.agents import Keystone

LANGUAGE = re.compile(r"[a-z]{2,3}(-[A-Za-z0-9]{2,8})*")
CURRENCY = re.compile(r"[A-Z]{3}")
NOTIFY = OwnField(type="choice", options=["all", "waiting", "none"], default="all", about=(
    "what is sent to them outside the app: all that happens, only what waits for them, or nothing"))
DAYS = OwnField(type="choices", options=list(WEEKDAYS), about="days on which nothing is sent to them")
CAPTCHAS = OwnField(type="choice", options=["agent", "ask", "person"], about=(
    "who deals with a page that asks for a human: their agent, their agent once they say so, or they themselves"))
MOST_SITES = 100
SET = "preferences"
"""The service with the settings of the run's person."""


class PreferenceError(KeystoneError):
    code = "preference.refused"


@dataclass(frozen=True)
class Setting:
    """One line of a person's settings."""

    name: str
    type: str
    about: str
    checked: Callable[[Any], Any]
    default: Any = None
    options: tuple[str, ...] = ()
    applied: bool = False
    """It changes their answers here."""


def _as(pattern: re.Pattern[str], what: str) -> Callable[[Any], str]:
    def checked(value: Any) -> str:
        if not isinstance(value, str) or not pattern.fullmatch(value):
            raise ValueError(f"it is no {what}")
        return value

    return checked


def _zone(value: Any) -> str:
    try:
        return zone(str(value)).key
    except KeystoneError as exc:
        raise ValueError(exc.advice) from exc


def _days(value: Any) -> list[str]:
    return checked_days(DAYS.checked(value))


def _sites(value: Any) -> list[str]:
    """Names of sites, as people write them: `https://www.example.org/start` is `www.example.org`."""
    if not isinstance(value, list) or len(value) > MOST_SITES or not all(isinstance(one, str) for one in value):
        raise ValueError(f"it takes a list of at most {MOST_SITES} sites")
    found = []
    for one in value:
        site = host_of(one if "://" in one else f"https://{one.strip()}")
        if "." not in site or any(c.isspace() for c in one.strip()):
            raise ValueError(f"'{one[:80]}' is no site: write it as `example.org`")
        found.append(site)
    return [*dict.fromkeys(found)]


class Preferences:
    def __init__(self, keystone: Keystone, config: PreferencesConfig | Mapping[str, Any] | None = None, *,
                 store: PreferenceStore | None = None) -> None:
        """`config`: the project's `preferences:` section unless given."""
        self.keystone = keystone
        self.config, self.given = settings_of(PreferencesConfig, "preferences", keystone.project, config)
        self.store: StoreInUse[PreferenceStore] = StoreInUse(keystone, store, PreferencesHere, LastingPreferences)
        self.settings = {s.name: s for s in self._settings()}
        keystone.services["preferences"] = self
        keystone.on_run.append(self._note)
        keystone.builder.notes.append(self._told)
        keystone.builder.forget()

    def __bool__(self) -> bool:
        return self.keystone.features.preferences and self.given

    def _settings(self) -> list[Setting]:
        config, languages = self.config, tuple(self.config.languages)
        language = OwnField(type="choice", options=list(languages)).checked if languages else _as(
            LANGUAGE, "language: write it as `en` or `pt-BR`")
        return [
            Setting("language", "choice" if languages else "text", "what they are answered in", language, None,
                    languages, "language" in config.apply),
            Setting("timezone", "text", "the times they are shown, as `Europe/London`", _zone, None, (),
                    "timezone" in config.apply),
            Setting("currency", "text", "the one they think in, as `EUR`",
                    _as(CURRENCY, "currency: write it as `EUR`"), None, (), "currency" in config.apply),
            Setting("notify", NOTIFY.type, NOTIFY.about, NOTIFY.checked, NOTIFY.default, tuple(NOTIFY.options)),
            Setting("quiet_hours", "text", "when nothing is sent to them, as `22:00-07:00` on their own clock; `none`: "
                    "at no time", checked_hours, config.quiet_hours),
            Setting("quiet_days", DAYS.type, DAYS.about, _days, list(config.quiet_days), tuple(DAYS.options)),
            *(Setting(name, f.type, f.about, f.checked, f.default, tuple(f.options), f.told)
              for name, f in config.fields.items()),
            *self._of_the_browser()]

    def _of_the_browser(self) -> list[Setting]:
        computer = self.keystone.computers.config
        if not computer.own_choices:
            return []
        return [
            Setting("captchas", CAPTCHAS.type, CAPTCHAS.about, CAPTCHAS.checked, computer.captchas,
                    tuple(CAPTCHAS.options)),
            Setting("trusted_sites", "sites", "where their agents type and click in the browser without asking first",
                    _sites, []),
            Setting("closed_sites", "sites", "what their agents leave alone in the browser", _sites, [])]

    async def of(self, person: Principal) -> dict[str, Any]:
        """Every setting's value for them, whether they set it or not."""
        return self._valued(await self.set_by(person))

    async def set_by(self, person: Principal) -> dict[str, Any]:
        """What they set themselves, as far as it still fits."""
        found = {}
        for name, value in (await (await self.store()).get(person.hashed_id())).items():
            if name in self.settings:
                try:
                    found[name] = self.settings[name].checked(value)
                except ValueError:
                    continue
        return found

    def _valued(self, own: Mapping[str, Any]) -> dict[str, Any]:
        return {name: own.get(name, setting.default) for name, setting in self.settings.items()}

    async def change(self, person: Principal, values: Mapping[str, Any]) -> dict[str, Any]:
        """Set these, all or none; None goes back to the default."""
        kept: dict[str, Any] = {}
        for name, value in values.items():
            if name not in self.settings:
                raise PreferenceError(f"there is no setting '{name}'", fix=f"there are: {', '.join(self.settings)}")
            try:
                kept[name] = None if value is None else self.settings[name].checked(value)
            except ValueError as exc:
                raise PreferenceError(f"{name}: {exc}") from exc
        await (await self.store()).set(person.hashed_id(), kept)
        await self._changed(person)
        return await self.of(person)

    async def reset(self, person: Principal) -> None:
        await (await self.store()).clear(person.hashed_id())
        await self._changed(person)

    async def _changed(self, person: Principal) -> None:
        if (timetable := self.keystone.services.get("timetable")) is not None:
            await timetable.changed(person)

    # what runs make of it

    async def _note(self, ctx: RunContext) -> None:
        """The run shows times as its person set it, and knows what its agents are to be told."""
        if not self:
            return
        values = await self.of(ctx.principal)
        ctx.services[SET] = told = {n: v for n, v in values.items() if v is not None and self.settings[n].applied}
        if "timezone" in told:
            ctx.principal = ctx.principal.model_copy(update={"timezone": told["timezone"]})
            ctx.display = ctx.display.model_copy(update={"timezone": told["timezone"]})
        if "captchas" in self.settings:
            ctx.services[OWN_CHOICES] = OwnChoices(values["captchas"], values["trusted_sites"], values["closed_sites"])
        own = [f"{name}: {_said(v)}" for name, v in told.items() if name in self.config.fields]
        add_own_words(ctx, *own)

    def _told(self, ctx: RunContext, question: str, state: dict[str, Any]) -> str | None:
        """What stands after the question (a context provider)."""
        values: dict[str, Any] = ctx.service(SET) or {}
        lines = []
        if "language" in values:
            lines.append(f"Write the whole answer in the language `{values['language']}`, also when the question is "
                         "written in another. Only when they ask for an answer in another language now, use that.")
        if "currency" in values:
            lines.append(f"They think in {values['currency']}. Amounts stay in the currency of the data and are named "
                         "with it; one in another currency needs a rate you hold.")
        lines += [f"{name}: {_said(v)}" for name, v in values.items() if name in self.config.fields]
        return "What the person set for themselves:\n" + "\n".join(f"- {line}" for line in lines) if lines else None


def _said(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    return ", ".join(value) if isinstance(value, list) else str(value)
