"""Permission-scoped browser exercise. No caller-supplied URLs or browser sessions."""
import argparse
import asyncio
import json
from dataclasses import asdict, dataclass
from typing import Protocol

from playwright.async_api import Page, Route, async_playwright

URL = "https://challenge.invalid/demo"
LIMIT = 3
SCENARIOS = ("success", "retry", "stuck", "unsupported")
HTML = """<!doctype html>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'">
<title>Keystone practice gate</title>
<h1>Confirm this practice run</h1>
<button id="confirm">Confirm</button>
<output id="state">ready</output>
<script>
const scenario = "SCENARIO";
const state = document.querySelector('#state');
const button = document.querySelector('#confirm');
let clicks = 0;
if (scenario === 'unsupported') state.textContent = 'manual';
button.onclick = () => {
  clicks++;
  if (scenario === 'stuck' || (scenario === 'retry' && clicks === 1)) {
    state.textContent = 'retry';
  } else {
    state.textContent = 'confirmed';
    button.disabled = true;
  }
};
</script>"""


@dataclass(frozen=True)
class Action:
    do: str
    target: str


@dataclass(frozen=True)
class Result:
    status: str
    reason: str
    attempts: int = 0


class Model(Protocol):
    async def plan(self, observation: str) -> Action: ...


class PracticeModel:
    async def plan(self, observation: str) -> Action:
        return Action("click", "confirm")


async def observe(page: Page) -> str:
    if page.url != URL or len(page.frames) != 1:
        raise ValueError("Unexpected document")
    return await page.locator("#state:visible").inner_text()


async def run(authorized: bool, scenario: str, model: Model) -> Result:
    if authorized is not True:
        return Result("denied", "explicit permission required")
    if scenario not in SCENARIOS:
        return Result("handoff", "unknown fixture")

    async def intercept(route: Route) -> None:
        request = route.request
        if request.url == URL and request.method == "GET" and request.is_navigation_request():
            await route.fulfill(content_type="text/html", body=HTML.replace("SCENARIO", scenario))
        else:
            await route.abort()

    attempts = 0
    try:
        async with async_playwright() as driver:
            browser = await driver.chromium.launch(timeout=15000)
            try:
                context = await browser.new_context(service_workers="block", accept_downloads=False)
                await context.route("**/*", intercept)
                page = await context.new_page()
                page.set_default_timeout(2000)
                await page.goto(URL)
                button = page.get_by_role("button", name="Confirm", exact=True)
                while attempts < LIMIT:
                    state = await observe(page)
                    if state not in ("ready", "retry"):
                        return Result("handoff", "unsupported verification", attempts)
                    action = await asyncio.wait_for(model.plan(state), timeout=2)
                    if type(action) is not Action or action != Action("click", "confirm"):
                        return Result("handoff", "action rejected", attempts)
                    if await observe(page) != state or not await button.is_enabled():
                        return Result("handoff", "page changed", attempts)
                    attempts += 1
                    await button.click()
                    after = await observe(page)
                    if after == "confirmed" and await button.is_disabled():
                        return Result("verified", "mock confirmation observed", attempts)
                    if after != "retry":
                        return Result("handoff", "ambiguous result", attempts)
                return Result("handoff", "attempt limit reached", attempts)
            finally:
                await browser.close()
    except Exception as error:
        return Result("handoff", type(error).__name__, attempts)


def main() -> int:
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--authorize-mock", action="store_true", help="Allow this run on the built-in fixture")
    parser.add_argument("--scenario", choices=SCENARIOS, default="success")
    args = parser.parse_args()
    result = asyncio.run(run(args.authorize_mock, args.scenario, PracticeModel()))
    print(json.dumps(asdict(result)))
    return {"verified": 0, "denied": 2, "handoff": 3}[result.status]


if __name__ == "__main__":
    raise SystemExit(main())
