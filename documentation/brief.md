# A short message each morning

Who wants one gets one message a day, at a time they choose: what waits for them, what is due, what is in their calendar, what happened since the last one, what their standing agents found, and parts of your own. It is off until the project has the section, and comes only to people who asked for it.

```yaml
notices:
  deliver: {impl: "myapp.mail:make"}       # the brief is a notice, so it needs `notices:`
brief:
  at: "08:00"                              # for who names no time of their own
  own:
    overdue: {title: Overdue loans, ask: "How many loans are overdue in all, and at which branch most?", only_changed: true}
    weather: {title: Weather, code: {impl: "myapp.weather:make"}}
```

```text
Your brief for Thursday 24 December

Waiting for you
- Purchase of titles: waits for your decision

Due today
- Order chairs for the poetry evening

Overdue loans
- There are 4 loans overdue in all as of today.
- Harbour branch has the most, with 2; Old Town and Station have 1 each.
_Data as of 24 Dec 2026 08:00 UTC._
```

## The sections

| Name | What is in it | Where it is read |
|---|---|---|
| `waiting` | what the person has to do | `GET /waiting` |
| `due` | open items of the to-do list with a day that has come | [to-dos](todos.md) |
| `calendar` | what is still to come today, when they connected a calendar | [accounts](connectors.md) |
| `happened` | what happened since the last brief and they have not seen | [notices](notices.md) |
| `standing` | news of their standing agents that they have not seen | [standing agents](standing-agents.md) |
| yours | a question to an agent (`ask`), or code (`code`) | |

`sections: [due, overdue]` says which, and in what order; `titles: {due: To do}` gives one of keystone's another title. A section with nothing to say is left out.

- **`ask`** is answered as the person, with nobody there: the agent changes nothing and asks nothing, and its figures are checked as everywhere. The brief has how the answer begins; the whole of it is in `last.parts[].whole`. It costs one run for each person and day.
- **`only_changed`** leaves the section out while nothing its answer rests on is another than in the last brief that had it. Code compares what was read, not the words.
- **`code`** gives a function of the person and of `look` (`since`, `now`, `zone`, `display`; `preferences`: what [the person set](preferences.md), by name; `names`: the sections this brief has, so that two don't say the same):

  ```python
  def make():
      async def weather(person, look):
          return ["Dry until noon."]        # a text, a list of lines, or None
      return weather
  ```

**A section that fails takes nothing from the others.** It is named at the end, under "Could not be read", with the reason. So is one that takes longer than `seconds` (120).

## What a person does

| Route | What it does |
|---|---|
| `GET /brief` | whether they want one, how, when the next one comes, its sections, and the last one |
| `PATCH /brief` | they want one from now on: `{"at": "07:30", "every": "workday", "empty": "line"}`, all of it optional |
| `POST /brief/sections/{name}` | `{"wanted": false}`: that section is in none of their next ones; `true` brings it back |
| `POST /brief/preview` | one as it would be now; nobody is told |
| `DELETE /brief` | they want none |

`empty` says what comes on a day with nothing to say: `nothing` (the default), or one `line` that says so.

**In a chat.** Give an agent the tool `morning_brief`, and "send me an overview every workday at 8:45" is enough. The person is asked once. It also switches the brief off, or says whether one comes.

## Good to know

- The time is on the person's own clock (`timezone` in [what a person sets](preferences.md)), and stays there when clocks change or they move.
- `every: workday` passes over the `weekend` and the `closed` days in the pack's `calendar.yaml`: `closed: [2026-12-25]`, or `{impl: "myapp.days:make"}` where `make()` gives `(date) -> bool`.
- One a day at most, however they change its time, and with several servers. A server that was away sends it late on the same day, never on the next.
- It comes in quiet hours too, since they chose its time. `notices.breaks_through: []` changes that.
- Who is signed out still gets what is kept here of their own. Sections of yours then say that they must sign in.
- **A brief leaves by mail or push with its content.** Other notices of chats only name the chat. If yours may not, send only `notice.title` from `deliver`.

In a program: `ks.services["brief"].want(person, {"at": "07:30"})`, `.section(person, name, wanted=False)`, `.write(person)`.

## Not built

Several people in one brief; a section that a model ranks or sums up over all others; reading it aloud by itself (an answer can be: [voice](voice.md)).
