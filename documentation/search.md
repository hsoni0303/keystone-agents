# Finding a chat by what was said

`GET /threads?search=spring roses` finds the person's chats that have these words. It is off until the server says so.

```yaml
server:
  search_chats: true      # questions and answers are kept once more, to be searched
```

A chat is found when all the words are in its title, or in one question with its answer. A word is found by its
beginning, so the list can be shown while somebody types, and its case and accents don't matter: `cafe` finds `Café`.
Chats whose title has the words come first, then what was said last. `?limit=` says how many (50, at most 200).

Each chat is as in `GET /threads`, with `found`, or null where only the title has the words:

```json
{"id": "t1", "title": "The spring show", "archived": false, "found": {
  "message_id": "m7-answer", "at": "2026-05-04T09:12:00Z",
  "pieces": [{"text": "…The ", "hit": false}, {"text": "roses", "hit": true}, {"text": " stand by the gate.", "hit": false}]}}
```

`message_id` is the question or the answer to scroll to, as `GET /threads/{id}/messages` names them. The pieces are plain
text: your app decides how a hit looks.

- Only one's own chats are found, archived ones too. An incognito chat never is.
- Deleting a chat deletes what was kept of it for this.
- Chats from before it was switched on are taken in by their person's next searches, 200 at a time, the last used first.
- With a database the search is Postgres's own index; without one the server looks through its memory. Both find the
  same.

It looks for words, not for meaning: `flowers` does not find `roses`. An agent that should find earlier answers by
meaning has the memory kind `past_chats` ([Memory](memory.md)). They are kept apart on purpose: a person who switches
memory off still finds their chats.

A word in a language written without spaces is found only from where the text around it begins.
