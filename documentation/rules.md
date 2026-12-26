# Standing rules

A tool that changes something waits for the person's yes each time. With standing rules a person settles that once: **allow** it without asking, **ask** about it, or **never** do it. Each person has their own rules, and only people can make them. No agent has a tool for it.

## Try it

`examples/library` has rules switched on:

```yaml
approvals:
  may_allow: [extend_loan]     # what a person may let run without being asked; patterns such as calendar_* work too
```

1. *"Give loan L-2207 two more weeks."* The run stops and asks.
2. The person makes a rule: `POST /rules` with `{"tool": "extend_loan", "may": "allow", "where": {"weeks": 2}}`.
3. *"Give loan L-2214 two more weeks."* It is done at once. Three weeks would still be asked about.

Without `approvals:` in the project there are no rules, and every tool that writes waits as before.

## The three choices

| `may` | What happens | For which tools |
|---|---|---|
| `allow` | the call runs without asking | only those the project lists under `may_allow` |
| `ask` | the person is asked, also for a tool that only reads | any |
| `never` | the call is refused, and the agent says so | any |

keystone's own tools (`calculate`, `recall`, `draft_request` and so on) can't be ruled on. `GET /rules/actions` lists those that can.

`where` limits a rule to calls with exactly these arguments. When several rules fit a call, the one with the most arguments counts. If two name equally many, the stricter one does: `never`, then `ask`, then `allow`.

## When "allow" doesn't count

The person is still asked when:

- **the run has read text from outside**: a web page, an attached file, the computer's screen, an error of a server you don't trust, or plain text from a tool of yours. That text could be what asks for the action. A tool of yours that returns data (JSON) doesn't count, unless you mark it `outside`.
- **an agent asked the question**, as in a chat an agent opened, or passed a message on to it while it was answered. The task there is not the person's own words.
- **the project no longer lists the tool** under `may_allow`. That holds for rules made earlier too.

A [standing agent](standing-agents.md) that works with nobody there never changes anything, whatever the rules say. A call the person wants to be asked about is refused in such a run.

## Said in the chat

"From now on always ask me before you send a reminder." With `approvals: {from_chat: true}` code hears that and acts at once, in this chat: the tool asks, whatever a rule allows. The client gets `keystone.rule.offered` (`id`, `tool`, `may`, `said`), and the person decides with a click whether it holds everywhere:

- `POST /rules/{id}/keep` makes it one of their rules, in place of looser ones for the same tool.
- `DELETE /rules/{id}` drops it.

What is said can only make things stricter: "just do it" allows nothing. "Never …" asks in this chat, and the click makes it `never`. Code reads English sentences, looks only at tools that act, and passes over what the person quotes.

## Over HTTP

| Route | What it does |
|---|---|
| `GET /rules` | the person's rules. `counts: false`: an `allow` the project no longer permits |
| `GET /rules/actions` | the tools a rule can be about, their arguments, whether each waits now (`waits`), and what may be chosen (`may`) |
| `POST /rules` | a rule: `tool`, `may`, and if wanted `where`. It replaces the rule for the same calls |
| `POST /rules/{id}/keep` | a rule from the chat holds everywhere |
| `DELETE /rules/{id}` | take it back |

A call that ran because of a rule is announced to the client as `keystone.action.allowed`, with the tool and the rule, so that the app can show it.

A rule is read when a run starts or goes on. One made while a run works counts from the next question or answer.

## Settings

| Setting | Default | What it does |
|---|---|---|
| `approvals.may_allow` | none | the tools a person may allow |
| `approvals.from_chat` | `false` | offer stricter rules from what a person says |
| `approvals.most` | 100 | rules a person may have |

`features.approvals: false` switches off approvals altogether: the tools that need one are then not offered.

## What rules don't cover

They are about tool calls. The sites and buttons of an agent's [computer](computer.md) have questions of their own.

## From Python

```python
from keystone.agents import Keystone
from keystone.core.principal import Principal

ks = Keystone(agents, approvals={"may_allow": ["extend_loan"]})
ana = Principal(user_id="ana")
await ks.rules.make(ana, "extend_loan", "allow", {"weeks": 2})
ks.rules.store = MyRules()     # your own RuleStore
```
