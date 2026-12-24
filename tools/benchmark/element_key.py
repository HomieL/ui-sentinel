"""Print the element key UI Sentinel uses for the element(s) a CSS selector selects.

Benchmark labels name elements by key ("testid=...", "#id", or a DOM path like
"div:nth-of-type(2)>button:nth-of-type(1)"). On real pages without ids those
paths are long; typing them by hand invites mistakes. This prints them instead.

How: render the page with the real collector (so the key comes from the same
code the diff uses), then match the selector's elements to collected elements
by tag and bounding box. Renders are deterministic, so boxes agree exactly.

Usage: python tools/benchmark/element_key.py PAGE.html "CSS selector" [--viewport desktop]
"""

from __future__ import annotations

import argparse
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

from ui_sentinel.render import open_stable_page, render_page


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("page", type=Path)
    parser.add_argument("selector")
    parser.add_argument("--viewport", default="desktop")
    args = parser.parse_args()
    location = args.page.resolve().as_uri()

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        # Step 1: what the collector sees (keys, tags, boxes).
        with tempfile.TemporaryDirectory() as scratch:
            render = render_page(browser, location, args.viewport, Path(scratch) / "shot.png")
        # Step 2: what the selector selects, measured in an identically stabilized page.
        with open_stable_page(browser, location, args.viewport) as page:
            targets = page.locator(args.selector).evaluate_all(
                """els => els.map(e => { const r = e.getBoundingClientRect();
                       return {tag: e.tagName.toLowerCase(), x: r.x + scrollX, y: r.y + scrollY, w: r.width, h: r.height}; })""")
        browser.close()

    if not targets:
        raise SystemExit(f"selector matched nothing: {args.selector}")
    # Step 3: same tag and the same box (within half a pixel) = the same element.
    for target in targets:
        matches = [e for e in render.elements if e.tag == target["tag"]
                   and abs(e.box.x - target["x"]) < 0.5 and abs(e.box.y - target["y"]) < 0.5
                   and abs(e.box.w - target["w"]) < 0.5 and abs(e.box.h - target["h"]) < 0.5]
        if len(matches) != 1:
            raise SystemExit(f"{target}: expected 1 collected element, found {[m.key for m in matches]}")
        print(matches[0].key)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
