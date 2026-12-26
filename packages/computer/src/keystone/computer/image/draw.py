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
  (globalThis.linesDrawn ??= []).push(...lines);
  return found; })"""

LETTERS = """.sheet, .sheet * {{
  color: {0} !important; -webkit-text-fill-color: {0} !important; text-shadow: none !important }}
.sheet text, .sheet tspan, .sheet textPath {{ fill: {0} !important }}"""

FAINT = """async pictures => {
  const [drawn, bare, marked] = await Promise.all(pictures.map(async data => {
    const image = await createImageBitmap(new Blob([Uint8Array.from(atob(data), c => c.charCodeAt(0))]));
    const on = new OffscreenCanvas(image.width, image.height).getContext('2d');
    on.drawImage(image, 0, 0);
    return on; }));
  const part = v => (v /= 255) <= .04 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4;
  const light = (d, i) => .2126 * part(d[i]) + .7152 * part(d[i + 1]) + .0722 * part(d[i + 2]);
  const scale = devicePixelRatio, found = new Set();
  for (const { on, said, left, right, top, bottom } of globalThis.linesDrawn) {
    const style = getComputedStyle(on), box = [left, top, right - left, bottom - top].map(v => Math.round(v * scale));
    // letters that are an outline, or a window on a picture, have no colour of their own
    if (box[2] < 1 || box[3] < 1 || style.fill === 'none' || parseFloat(style.webkitTextStrokeWidth)
        || on.closest('[style*="clip"]') || style.backgroundClip === 'text') continue;
    const [a, b, c] = [drawn, bare, marked].map(one => one.getImageData(...box).data);
    let all = 0, seen = 0;
    for (let i = 0; i < a.length; i += 4) {
      if (Math.abs(b[i] - c[i]) + Math.abs(b[i + 1] - c[i + 1]) + Math.abs(b[i + 2] - c[i + 2]) < 150) continue;
      const [one, other] = [light(a, i), light(b, i)];
      all++; seen += (Math.max(one, other) + .05) / (Math.min(one, other) + .05) > 1.7; }
    if (!all) found.add(`${said} is hidden behind something`);
    else if (seen < all * .75) found.add(`${said} can hardly be read: its colour is too close to what is behind it`);
  }
  return [...found]; }"""


def _faint(page: Any) -> list[str]:
    """The words that don't stand out: the sheets are drawn as they are, without their letters, and with loud ones."""
    pictures = [page.screenshot(full_page=True, animations="disabled")]
    for color in ("transparent", "#f0f"):
        style = page.add_style_tag(content=LETTERS.format(color))
        pictures.append(page.screenshot(full_page=True, animations="disabled"))
        style.evaluate("style => style.remove()")
    faint: list[str] = page.evaluate(FAINT, [base64.b64encode(p).decode() for p in pictures])
    return faint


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
        found["wrong"] += _faint(page)
        if not given["only_look"]:
            sheets = page.locator(".sheet").all()
            found["pictures"] = [base64.b64encode(s.screenshot(animations="disabled")).decode() for s in sheets]
            high = height or max(int((s.bounding_box() or {"height": 900})["height"]) + 1 for s in sheets)
            pdf = page.pdf(width=f"{width}px", height=f"{high}px", print_background=True)
            found["pdf"] = base64.b64encode(pdf).decode()
        browser.close()
    return found


sys.stdout.write(f"\n{json.dumps(draw(json.loads(sys.stdin.buffer.read())))}\n")
