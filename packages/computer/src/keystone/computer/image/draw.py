"""Draws the sheets of a design (`<section class="sheet">`) in a container that has nothing else and no network. Reads
`{"page": html, "width", "height", "only_look"}`; height 0: as high as what is on it. Prints in its last line
`{"wrong": [what can't be read], "pictures": [base64 PNG], "pdf": base64}`."""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

WRONG = """() => [...document.querySelectorAll('.sheet')].flatMap((sheet, n) => {
  const edge = sheet.getBoundingClientRect(), found = [], lines = [];
  const many = document.querySelectorAll('.sheet').length > 1;
  const where = many ? ` on sheet ${n + 1}` : '';
  const walk = document.createTreeWalker(sheet, NodeFilter.SHOW_TEXT);
  for (let node; (node = walk.nextNode());) {
    const text = node.textContent.trim(), on = node.parentElement;
    if (!text || on.closest('.bleed, title, desc, defs')) continue;
    const range = document.createRange(); range.selectNodeContents(node);
    const box = range.getBoundingClientRect(), said = `“${text.slice(0, 50)}”${where}`;
    if (!box.width) { found.push(`${said} is not to be seen`); continue; }
    const out = Math.max(edge.left - box.left, box.right - edge.right, edge.top - box.top, box.bottom - edge.bottom);
    if (out > 2) found.push(`${said} runs ${Math.round(out)} px out of its sheet`);
    for (let up = on; up && up !== sheet; up = up.parentElement) {
      const style = getComputedStyle(up), around = up.getBoundingClientRect();
      if (style.overflow !== 'visible' && !(up instanceof SVGElement)
          && (box.bottom > around.bottom + 3 || box.right > around.right + 3)) {
        found.push(`${said} is cut off by the box around it`); break; } }
    if (!(on instanceof SVGElement) && parseFloat(getComputedStyle(on).fontSize) < edge.width / 110)
      found.push(`${said} is too small to be read (${getComputedStyle(on).fontSize} on a sheet ${edge.width} px wide)`);
    // the letters themselves: a line is higher than they are
    const faint = parseFloat(getComputedStyle(on).opacity) < .4;
    for (const { left, right, top, height } of faint ? [] : range.getClientRects())
      lines.push({ on, said, left, right, top: top + height * .2, bottom: top + height * .8 });
  }
  for (const [i, a] of lines.entries()) for (const b of lines.slice(i + 1)) {
    const over = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
    if (a.on !== b.on && Math.min(a.right, b.right) - Math.max(a.left, b.left) > 3
        && over > Math.min(a.bottom - a.top, b.bottom - b.top) * .2)
      found.push(`${a.said} and ${b.said} stand on each other`);
  }
  if (!sheet.innerText.trim() && !sheet.querySelector('svg')) found.push(`nothing stands${where || ' on the sheet'}`);
  return found; })"""


def draw(given: dict[str, Any]) -> dict[str, Any]:
    width, height = given["width"], given["height"]
    file = Path.home() / "design.html"
    file.write_text(given["page"], "utf-8")
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chromium")
        page = browser.new_page(viewport={"width": width, "height": height or 900},
                                device_scale_factor=2 if width < 1000 else 1)
        page.goto(file.as_uri())
        page.wait_for_timeout(100)
        found: dict[str, Any] = {"wrong": list(dict.fromkeys(page.evaluate(WRONG))), "pictures": [], "pdf": ""}
        if not given["only_look"]:
            sheets = page.locator(".sheet").all()
            found["pictures"] = [base64.b64encode(s.screenshot(animations="disabled")).decode() for s in sheets]
            high = height or max(int((s.bounding_box() or {"height": 900})["height"]) + 1 for s in sheets)
            pdf = page.pdf(width=f"{width}px", height=f"{high}px", print_background=True)
            found["pdf"] = base64.b64encode(pdf).decode()
        browser.close()
    return found


sys.stdout.write(f"\n{json.dumps(draw(json.loads(sys.stdin.buffer.read())))}\n")
