# keystone-core

What the other keystone packages stand on. Tool results are held by code, and an answer cites a figure by its reference
(`{p1.loans}`) instead of typing it, so code writes the number with its unit.

```python
from keystone.core import RunContext, render
from keystone.core.holding import hold

ctx = RunContext()
hold(ctx, {"branch": "Harbour", "loans": 41208, "fines": 1250.5}, units={"fines": "money:EUR"})

print(render("{p1.branch} lent {p1.loans} books and took {p1.fines} in fines.", ctx.results, ctx.display).text)
# Harbour lent 41,208 books and took €1,250.50 in fines.
```

It also has the parts the packages share: agents described in files, settings, units, dates, events and errors.

You rarely install it by itself. See [keystone-verify](../verify/README.md) to check answers, and the
[main README](../../README.md) for agents. Apache-2.0.
