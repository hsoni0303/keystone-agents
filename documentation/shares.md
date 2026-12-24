# Share a chat

A person can give others a link to a chat. The link shows a copy of what was answered until then. It is off until the
project has the section.

```yaml
shares:
  open_to: signed_in                             # or `anyone`: whoever has the link, without signing in
  link: "https://app.example/shared#{key}"       # the page of your app that shows it
```

| Setting | Default | What it does |
|---|---|---|
| `open_to` | `signed_in` | who can read with a link: people signed in to the same workspace, or `anyone` |
| `link` | none | your page; `{key}` is where the key goes |
| `days` / `most_days` | 30 / 365 | how long a link works when nothing is said, and the longest a person may say |
| `most` | 100 | links a person may have |
| `dir` | `var/shares` | where the copies of shared files are kept |

## What somebody with the link can see

- the chat's title, each question with its checked answer as it was that day, and when it was asked;
- the names and contents of the files the person named when they shared, and no others;
- when the link was made and when it ends.

**Not:** who shared it, what was asked later, a question without an answer, what agents did on the way (tool calls,
sources they read, reasoning), the binder and its instructions, what is remembered of the person, or that the chat has
other files. An answer is shown whole: a name or a figure in it is shown too, so read it before you share.

## Use it

```bash
curl -X POST localhost:8000/threads/$CHAT/shares -H "content-type: application/json" -d '{"days": 7, "files": ["file1"]}'
# {"id": "…", "key": "…", "link": "https://app.example/shared#…", "expires_at": "…", …}
curl localhost:8000/shared -H "x-keystone-share: $KEY"
```

The key is told once. The server keeps only its hash, so a lost link can't be looked up: end it and make another. The
key goes in a header and, in your link, behind a `#`: browsers don't send that part, so no server log has it.

| Route | What it does |
|---|---|
| `POST /threads/{id}/shares` | make a link; `days`, `files` (ids such as `file1`, `artifact1`) |
| `GET /threads/{id}/shares`, `GET /shares` | the person's links |
| `DELETE /shares/{id}` | end one |
| `GET /shared`, `GET /shared/files/{file_id}` | what a link shows |

A link ends on its day, when its person ends it, and when the chat is deleted; the copy is then deleted. A wrong key and
an ended one get the same answer. An incognito chat can't be shared. A file of a binder can't go along: attach it to the
chat first.

Answers carry `X-Robots-Tag: noindex`. Your own page needs it too: send that header, or put
`<meta name="robots" content="noindex">` in it, and don't block it in robots.txt, or a search engine never reads the rule.
