# What a person sets for themselves

Each person can say in which language they are answered, their time zone, the currency they think in, how they want to be
notified, and whatever your app adds. It is off until the project has the section.

```yaml
preferences:
  apply: [language, timezone, currency]      # what may change answers; default: nothing
  languages: [en, nl]                        # those offered; default: any
  fields:                                    # your own
    branch: {type: choice, options: [Harbour, Old Town], default: Old Town, told: true, about: the branch they go to}
    large_print: {type: yes_no}
```

| Setting | Default | What it does |
|---|---|---|
| `apply` | none | `language`: the answer is written in it, unless they ask for another. `timezone`: times are shown in it, and standing agents they set up run by it. `currency`: agents are told of it |
| `languages` | any | the languages offered, as `en` or `pt-BR` |
| `quiet_hours` | `none` | when nothing is sent to who set no hours of their own: `22:00-07:00` |
| `quiet_days` | none | days on which nothing is sent to who set none: `[saturday, sunday]` |
| `fields` | none | fields of your app's own |

A field has a `type` (`text`, `number`, `yes_no`, `choice`, `choices`), `options` for the last two, a `default`, `about`,
`most` (characters of a text) and `told`: whether agents hear of it with each question. A field without `told` is for
your app only.

**No amount is converted.** A currency says how the person thinks, not what the data is in: an amount keeps the currency
it was read in, and the agent needs a rate it holds to give another. Agents are told the time of the question in the person's zone.
What counts as today stays the project's
(`calendar.yaml`), so that two people who ask for "this month" get the same figures.

## Use it

| Route | What it does |
|---|---|
| `GET /preferences` | every setting: type, options, default, value, whether the person set it, whether it changes answers |
| `PATCH /preferences` | `{"values": {"language": "nl", "branch": null}}`; null goes back to the default. All or nothing |
| `DELETE /preferences` | everything back to its default |

With `computer: {own_choices: true}` a person also sets how their agents may use the browser: [captchas](computer.md#captchas), `trusted_sites` and `closed_sites`.

What a person set and no longer fits, because the project changed, counts as not set.

`notify` (`all`, `waiting`, `none`), `quiet_hours` and `quiet_days` say what is sent to them outside the app, and when: [notices](notices.md#quiet-hours). A field of your own can't be called `quiet_hours` or `quiet_days`.
