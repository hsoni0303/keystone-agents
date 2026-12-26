# Permission-gated browser practice

Run from the repository root with Python 3.11+ and uv in a fresh checkout.

```sh
uv venv
uv pip install playwright==1.66.1
.venv/bin/python -m playwright install chromium
.venv/bin/python examples/browser_challenge/demo.py
.venv/bin/python examples/browser_challenge/demo.py --authorize-mock --scenario retry
.venv/bin/python -m unittest discover -s examples/browser_challenge -t examples -v
```

The first demo intentionally exits 2 before browser startup. The flag grants
one invocation permission to click Confirm up to three times on the embedded
practice page. JSON reports status, reason and attempts. Success exits 0.
Handoff exits 3 and closes the disposable browser. Surface the reason to a
human and stop the workflow. No live session is transferred or resumed.

| Scenario | Expected outcome | Clicks |
|---|---|---|
| success (default) | verified | 1 |
| retry | verified | 2 |
| stuck | handoff | 3 |
| unsupported | handoff | 0 |

## Boundaries

Playwright fulfills the exact https://challenge.invalid/demo navigation from
memory and aborts other routed requests. The fixture disallows subresources
and the context blocks service workers. There is no URL or profile input.
This is a trusted fixture demo, not a sandbox for arbitrary pages or plugins.

The observer checks the document URL and frame count and reads visible state.
An injectable async Model receives that state alone and proposes a structured
action. The controller checks the action and page again before a fixed
role-based click. Only an explicit retry state permits another attempt.
Verification requires both visible confirmation and a disabled button.
Browser errors, model errors and unknown outcomes stop for human review.
Model timeouts assume cooperative async code.

Tests use the CLI with headless Chromium for authorized scenarios, exercise a
rejected model action and use a page double for the origin guard. Verification
covers only the mock DOM. This example leaves Keystone's production browser
and CAPTCHA handoff unchanged. No external provider, live challenge, remote
model, human notification system or server-side acceptance is tested.
