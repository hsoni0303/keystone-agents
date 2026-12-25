# keystone-verify

Checks what a model wrote against the data it was given. A number that stands nowhere in the data is refused, with a
reason the model can act on. A number that is certainly one of yours is linked to it. No model is called.

```python
from keystone.core import RunContext
from keystone.core.holding import hold
from keystone.verify import Answer, CheckContext, verify

ctx = RunContext()
hold(ctx, {"rows": [{"branch": "Harbour", "loans": 41208}, {"branch": "Old Town", "loans": 38950}]})

for text in ("Harbour lent 41,208 books.", "Harbour lent 45,000 books."):
    verdict = verify(Answer(summary=text), CheckContext(ctx.results), {"figures": "send_back"})
    print(verdict.accepted, [issue.message for issue in verdict.refused])
# True []
# False ['\'45,000\' is typed: it matches no figure you hold; cite a reference, or calculate it first']
```

`hold` keeps what your tools returned; `verify` runs the checks you name. The others look at references, comparisons
("higher than", "doubled"), names and caveats: `keystone.verify.CHECKS.names()` lists them, and `@check` adds your own.

What it can't see: a number that is in the data but is given to the wrong thing may pass, and so do bare years, numbers
written as a name ("level 95"), and any number the person or a tool's arguments used, whatever unit it is given.

[keystone-agents](../../README.md) runs these checks in its agents and sends a refused answer back. Apache-2.0.
