# Permission-gated browser practice

Run from the repository root with Python 3.11+ and uv in a fresh checkout.

```sh
uv venv
uv pip install playwright==1.66.1
.venv/bin/python -m playwright install chromium
.venv/bin/python examples/browser_challenge/demo.py
.venv/bin/python examples/browser_challenge/demo.py --authorize-mock --scenario retry
.venv/bin/python -m unittest discover -s examples/browser_challenge -t examples -p test_demo.py -v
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

## Opt-in visual practice in keystone-agents

Use Python 3.12+ for the package example. After installing Playwright and
Chromium as above, run these commands from the repository root.

```sh
uv pip install 'langchain-core>=1.9.4,<2'
export PYTHONPATH="$PWD/packages/agents/src"
.venv/bin/python examples/browser_challenge/visual_demo.py choice --authorize-mock
.venv/bin/python -m unittest discover -s examples/browser_challenge -t examples -v
```

The CLI uses scripted answers. Choose `text` to enter an uppercase word,
`choice` to match one of two shapes, `slider` to move a range input with
arrow keys, or `rotation` to turn an arrow in clockwise quarter turns.
The script demonstrates browser controls and does no image recognition.

In an async Keystone application with an existing ModelProvider named
`models`, select an approved vision-capable model and pass an explicit
per-run authorization decision. Install Playwright separately as above.

```python
from keystone.practice.visual import KeystoneVision, practice

result = await practice("text", KeystoneVision(models, "vision"),
                        authorized=operator_approved)
```

Authorization includes sending the synthetic card screenshot to the selected
model. The provider must support PNG data URLs and plain JSON replies.
A custom Vision implementation can instead implement async propose(kind, png)
and return a JSON string with exactly two fields, do and value. Allowed pairs
are fill with 1–8 uppercase letters, choose with 1 or 2, slide with 0–10,
and rotate with 0–3. Return null as JSON to abstain.

Only the in-memory https://practice.invalid/card document is served. No
arbitrary browser, image or URL enters the runner. A trusted provider receives
only the card image and instructions. Each proposal has a 12-second timeout
within a cooperative 60-second run budget. Only an explicit retry resets the
card, up to three attempts total. On handoff, stop and ask a human to review
the reason. No session is transferred. This API is separate from production
browser tools. Live verification remains a human task.

The visual tests use scripted model responses. The visual extension has
not been run or evaluated for recognition accuracy.
