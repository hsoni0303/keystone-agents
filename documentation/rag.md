# Searching documents

Agents can search folders of documents and answer with the document and page they used. Tables stay tables, so an agent can filter them and add them up. The whole example is in `examples/museum`.

```yaml
knowledge:
  visitors:
    about: Opening hours, tickets, rules, and what there is for families.   # agents read this to choose where to search
    sources: [documents/visitors]        # files and folders of the project
    embeddings: embedder                 # one of your `models:`; leave out to search by words alone
    order: {model: local}                # a model takes a second look at the best thirty
  staff:
    about: How the museum is run, for those who work here.
    sources: [documents/staff]
    roles: [staff]                       # asked on every search

agents:
  desk:
    kind: worker
    knowledge: [visitors, staff]         # this alone gives it `search_docs` and `read_document`
    tools: [query, calculate]            # to work with the tables it finds
```

```bash
keystone knowledge update                          # read what is new or changed, drop what is gone
keystone knowledge update visitors --again         # read everything anew
keystone knowledge status                          # what is indexed, when it was read, what could not be read
keystone knowledge search visitors "Can I bring my dog?" --role staff
```

Run `update` when documents change, by hand or from a scheduled job. Nothing watches the folder.

## What is read

PDF, Word, PowerPoint, Excel, CSV, Markdown, HTML, text and pictures. PDF, Office files and pictures need `pip install "keystone-agents[files]"`, HTML needs `[web]`; the search itself needs no extra. Scanned pages are read when one of your models can see (`files.pictures`). The limits for one file are those of `files.read`.

Pages set in two columns are read one column after the other, and text along the edge of a page is kept apart from the running text. A file can lose something on the way: pages over the limit, rows or columns of a very long table, a picture on a page of text that nobody read. `keystone knowledge status` and the passage itself say so, with the page.

A file that can't be read is named by `update`, with the reason, and what was indexed of it before stays.

## How it finds things

1. Every passage is found by its words and, with `embeddings`, by its meaning. The two scores are added, 60% for meaning (`meaning: 0.6`).
2. With `order`, a model reads the best thirty. What it names comes first; the nearest others follow, marked as only coming close.
3. The agent gets the best six (`show`), each with its document, page and heading. It is told to say so when none of them answers.

What each step brings, measured on two public question sets (nDCG@10, 1 is perfect):

| | Scientific abstracts (5,183) | Encyclopedia articles (35) |
|---|---|---|
| Words alone | 0.671 | 0.902 |
| Meaning alone | 0.644 | 0.855 |
| Both | 0.724 | 0.930 |
| Both, then a second look | **0.771** | **0.971** |

So search by words is a fair start, embeddings help, and the second look helps most.

**Keep the second look quick.** It needs no long thinking: a model that thought at length took much longer and was no better. On a server of your own, say what a low effort means:

```yaml
models:
  local:
    model: qwen3.8-flash-next
    base_url: env:MODEL_URL
    effort_params:
      low: {extra_body: {chat_template_kwargs: {enable_thinking: false}}}
```

A reranking model on a server with `/rerank` works too: `order: {model: reranker, by: scoring}`.

## Reading on

A search hands over single passages. The exception to a rule may stand in the next one, and a list of steps may go on over a page. So an agent with `knowledge:` also has the tool `read_document`. It opens a document that was found:

- around a passage: the three passages before it and the three after it;
- by its pages: `3`, or `3-5`;
- its tables, as lists that `query` can work on.

Roles are asked again each time a document is opened.

It is on by default. In a rule book of 140 passages, where many rules have an exception that doesn't say what it belongs to, an agent without it gave a wrong answer to at least 5 of 18 questions, and sounded sure each time. With it, all 18 were right. It costs tokens: about 35,000 for such a question instead of 22,000, and 10,000 instead of 6,000 for a plain one. If your documents are short, or each passage stands on its own, switch it off:

```yaml
knowledge:
  handbook:
    about: The staff handbook.
    sources: [documents/handbook]
    opens: false          # search only
```

A collection with a `retriever` of your own can't be opened: we only see the passages it returns.

In Python: `await ks.knowledge.collection("handbook").read("leave.pdf", principal, pages=range(3, 5))`.

## In place of ours

| Part | Setting |
|---|---|
| The whole search | `retriever: my_wiki:retriever`, any LangChain retriever, instead of `sources` |
| Embeddings | `embeddings: {impl: my_project:MyEmbeddings}`, any LangChain embeddings |
| The second look | `order: {impl: my_project:order}`: given the question and the texts, it returns the places of those that help |
| Reading a file | `collection.put(name, document)` with a `Document` you made |

And ours elsewhere:

```python
ks = Keystone.from_yaml("examples/museum")
visitors = ks.knowledge.collection("visitors")
await visitors.update()
found = await visitors.search("Can I bring my dog?", principal)
retriever = visitors.as_retriever(principal)      # a LangChain retriever for a chain or graph of your own
```

## Good to know

- `roles` is asked on every search, not when documents are read. An agent sees that a collection exists and what it is about, even when the person may not search it.
- What a document says is data: it reaches the model fenced, and is never followed as an instruction.
- Agents can work with times as a document writes them. "Open until nine, last visitors forty-five minutes before" becomes `clock(21) - 45`, which reads 20:15.
- The index is one file per collection under `var/knowledge`. Search reads it whole into memory. 5,000 passages take about 50 ms, 50,000 about half a second; for much more, give a `retriever` over a vector database.
- Splitting of words into stems, and the words too common to count, are for English. Chinese, Japanese and Korean are searched by pairs of characters. Thai, Lao and Khmer aren't yet: use `embeddings` for them.
- After an upgrade, run `keystone knowledge update` once: when files are read in a better way, they are read anew. Until then the old index is still searched.
