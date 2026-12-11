"""Render one page at one viewport and record everything the diff stages need.

One call to `render_page` = one fresh browser context = one screenshot plus
one structural snapshot. A fresh context per render means no cookies, cache
or storage leak from one render into the next, which matters because base
and head must be rendered under identical conditions.

What is ours vs. borrowed (we only hand-write what has no proven library):
  - Page stabilization:  @argos-ci/browser (vendored, MIT), the script the
                         Argos Playwright SDK injects: waits for fonts, images
                         and aria-busy loaders; hides carets and scrollbars;
                         pauses GIF/SVG animations; stabilizes font rendering.
  - Time / randomness:   Playwright's clock API + a seeded Math.random.
  - Accessibility rules: axe-core 4.14.1 (Deque), vendored, injected as-is.
  - Accessibility tree:  Playwright's aria_snapshot().
  - Geometry checks:     ours (js/collect_page.js), because no maintained
                         library detects truncation/overlap/occlusion.

Noise controls (the `noise_controls` option) exist to make two renders of the
SAME page produce the SAME output. The noise experiment (noise_experiment.py)
measures how much they help.

The network sandbox is NOT a noise control: it is always on, because the
renderer must never send data to the outside world (form posts, payments,
analytics) while testing a PR.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import Browser, Page, Route
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from ui_sentinel.models import Box, ElementSnapshot, PageIssue, RenderResult

# Step 0: fixed configuration.

# Viewport sizes (CSS px). Chosen to sit on common device classes:
# desktop laptop, portrait iPad, modern iPhone.
VIEWPORTS: dict[str, tuple[int, int]] = {
    "desktop": (1440, 900),
    "tablet": (768, 1024),
    "mobile": (390, 844),
}

# Computed-style properties we record per element. A fixed short list, not
# every property: the full list is ~350 properties and mostly irrelevant,
# and inherited ones would multiply the noise.
STYLE_PROPERTIES: tuple[str, ...] = (
    "color",
    "background-color",
    "font-size",
    "font-weight",
    "font-family",
    "display",
    "visibility",
    "opacity",
    "position",
    "z-index",
    "border-top-color",
    "text-decoration-line",
)

# The time the page sees when the clock is frozen. Any fixed value works; it
# only has to be the same for base and head.
FROZEN_TIME = dt.datetime(2026, 1, 1, 12, 0, 0, tzinfo=dt.timezone.utc)

# Extra CSS applied (through Argos's `argosCSS` option) while the page is
# measured and captured. Argos does not stop CSS animations/transitions itself
# (its SDK relies on Playwright's screenshot option for that), but we measure
# element boxes BEFORE the screenshot, so motion must be frozen for the
# structural snapshot too.
FREEZE_MOTION_CSS = """
*, *::before, *::after {
  animation: none !important;
  transition: none !important;
  scroll-behavior: auto !important;
}
"""

# Replaces Math.random with a seeded generator (mulberry32) before any page
# script runs, so "random" content (shuffled lists, random IDs) is the same
# on every render. Runs via add_init_script, i.e. before the page's own JS.
SEEDED_RANDOM_INIT_SCRIPT = """
(() => {
  let seed = 0x5eed1234;
  Math.random = function () {
    seed |= 0; seed = (seed + 0x6D2B79F5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
})();
"""

PACKAGE_DIR = Path(__file__).parent
COLLECT_PAGE_JS = (PACKAGE_DIR / "js" / "collect_page.js").read_text(encoding="utf-8")
ARGOS_BROWSER_JS = (PACKAGE_DIR / "vendor" / "argos_browser" / "argos-browser.iife.js").read_text(encoding="utf-8")
# Explicit UTF-8: the minified file contains non-ASCII characters, and the
# platform default encoding (e.g. GBK on a Chinese-locale Windows) cannot decode it.
AXE_CORE_JS = (PACKAGE_DIR / "vendor" / "axe_core" / "axe.min.js").read_text(encoding="utf-8")

# How long to wait for Argos's stability conditions (fonts, images, loaders).
STABILITY_TIMEOUT_MS = 10_000

# axe-core rule sets to run: WCAG 2.0/2.1 level A and AA. These cover the
# regressions a UI PR typically introduces (missing names/labels, contrast).
AXE_OPTIONS = {
    "resultTypes": ["violations"],
    "runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]},
}


class PageNotStableError(RuntimeError):
    """The page never met Argos's stability conditions (fonts, images, aria-busy) in time.

    Its own type so the service can treat it as a transient infrastructure
    failure (e.g. a slow preview deployment) and retry, unlike a code bug.
    """


@dataclass(frozen=True)
class RenderOptions:
    noise_controls: bool = True
    # Hosts the page may load from over http(s). Everything else is blocked.
    allowed_hosts: tuple[str, ...] = ("127.0.0.1", "localhost")


def to_url(page_location: str) -> str:
    """Accept either a URL or a local file path; return a URL."""
    if "://" in page_location:
        return page_location
    return Path(page_location).resolve().as_uri()


def _sandbox_route_handler(allowed_hosts: tuple[str, ...]):
    """Build the network-sandbox handler used by every render.

    Rules:
      1. file:, data:, blob: requests are local; allow them (read-only).
      2. http(s) requests to hosts outside the allowlist are blocked, so a
         page under test cannot reach analytics, ads, or third-party APIs.
      3. Any non-GET request is blocked, even to allowed hosts, so rendering
         can never submit a form, place an order, or send a message.
    """

    def handle(route: Route) -> None:
        request = route.request
        parsed = urlparse(request.url)
        if parsed.scheme in ("file", "data", "blob"):
            route.continue_()
            return
        if request.method != "GET":
            route.abort("blockedbyclient")
            return
        if parsed.scheme in ("http", "https") and parsed.hostname not in allowed_hosts:
            route.abort("blockedbyclient")
            return
        route.continue_()

    return handle


def stabilize_page(page: Page) -> dict:
    """Run Argos's stabilization and wait until the page is stable.

    Returns the Argos context, which must be passed to `release_page` after
    the screenshot so Argos can undo its temporary changes.
    """
    argos_context = {
        "fullPage": True,
        "argosCSS": FREEZE_MOTION_CSS,
        # stabilizeSticky rewrites position:fixed/sticky to absolute for full-page
        # screenshots. We also record computed styles as evidence, and that
        # rewrite made a PR's `position: fixed` show up as "absolute" in reports.
        # All other Argos plugins stay on (their defaults).
        "options": {"stabilizeSticky": False},
    }
    # Step 1: inject the vendored script; it defines window.__ARGOS__.
    page.add_script_tag(content=ARGOS_BROWSER_JS)
    # Step 2: apply the stabilizations (hide carets/scrollbars, pause GIFs, inject argosCSS...).
    page.evaluate("ctx => { window.__ARGOS__.beforeAll(ctx); window.__ARGOS__.beforeEach(ctx); }", argos_context)
    # Step 3: poll Argos's stability check (fonts loaded, images decoded, no aria-busy...).
    try:
        page.wait_for_function("ctx => window.__ARGOS__.waitFor(ctx)", arg=argos_context,
                               timeout=STABILITY_TIMEOUT_MS)
    except PlaywrightTimeoutError as error:
        # Say WHY the page never became stable instead of a bare timeout.
        reasons = page.evaluate("ctx => window.__ARGOS__.getWaitFailureExplanations(ctx)", argos_context)
        raise PageNotStableError(f"page did not become stable within {STABILITY_TIMEOUT_MS} ms: {reasons}") from error
    return argos_context


def release_page(page: Page, argos_context: dict) -> None:
    """Undo Argos's temporary changes (good hygiene; the context is closed right after anyway)."""
    page.evaluate("() => { window.__ARGOS__.afterEach(); window.__ARGOS__.afterAll(); }")


def run_axe(page: Page) -> list[dict]:
    """Run axe-core and return one entry per (violated rule, element).

    Only elements addressed by a single CSS selector are kept: a multi-part
    target means the element is inside an iframe or shadow root, which the
    rest of the pipeline does not handle yet.
    """
    # Step 1: inject axe-core (defines window.axe), then run it with our rule set.
    #   This is all the axe-playwright-python wrapper did; see vendor/axe_core/README.md.
    page.add_script_tag(content=AXE_CORE_JS)
    response = page.evaluate("options => window.axe.run(document, options)", AXE_OPTIONS)
    # Step 2: flatten to one entry per (rule, element).
    flattened = []
    for violation in response["violations"]:
        for node in violation["nodes"]:
            target = node.get("target") or []
            if len(target) != 1 or not isinstance(target[0], str):
                continue
            flattened.append({
                "ruleId": violation["id"],
                "impact": violation.get("impact") or "",
                "help": violation.get("help", ""),
                "selector": target[0],
            })
    return flattened


@contextmanager
def open_stable_page(
    browser: Browser,
    page_location: str,
    viewport_name: str,
    options: RenderOptions = RenderOptions(),
) -> Iterator[Page]:
    """Open `page_location` exactly the way render_page sees it, and yield the settled Page.

    Shared by render_page (snapshot + screenshot) and verify.py (checklist
    assertions), so both look at the same page state under the same noise controls.
    """
    width, height = VIEWPORTS[viewport_name]

    # Step 1: a fresh, isolated browser context.
    #   device_scale_factor=1 so 1 CSS px == 1 screenshot px (boxes line up with pixels).
    #   Locale, timezone and color scheme are pinned so they cannot differ between runs.
    context = browser.new_context(
        viewport={"width": width, "height": height},
        device_scale_factor=1,
        locale="en-US",
        timezone_id="UTC",
        color_scheme="light",
        reduced_motion="reduce" if options.noise_controls else "no-preference",
    )
    try:
        # Step 2: network sandbox (always on).
        context.route("**/*", _sandbox_route_handler(options.allowed_hosts))

        page = context.new_page()

        # Step 3: noise controls that must be installed BEFORE the page's scripts run.
        if options.noise_controls:
            page.add_init_script(SEEDED_RANDOM_INIT_SCRIPT)
            # Date.now()/new Date() always return FROZEN_TIME; timers still run.
            page.clock.set_fixed_time(FROZEN_TIME)

        # Step 4: load and wait until the network is quiet.
        page.goto(to_url(page_location), wait_until="load")
        page.wait_for_load_state("networkidle")

        # Step 5: stabilize (Argos) when noise controls are on.
        argos_context = stabilize_page(page) if options.noise_controls else None

        yield page

        if argos_context is not None:
            release_page(page, argos_context)
    finally:
        # Always close the context, even on error, so worker processes do not leak browser memory.
        context.close()


def render_page(
    browser: Browser,
    page_location: str,
    viewport_name: str,
    screenshot_path: Path,
    options: RenderOptions = RenderOptions(),
) -> RenderResult:
    """Render `page_location` at `viewport_name` and return its snapshot."""
    width, height = VIEWPORTS[viewport_name]

    # Steps 1-5 (context, sandbox, noise controls, load, stabilization): see open_stable_page.
    with open_stable_page(browser, page_location, viewport_name, options) as page:
        # Step 6: accessibility rule violations (axe-core).
        axe_violations = run_axe(page)

        # Step 7: structural snapshot (elements, styles, geometry issues, axe targets resolved to keys).
        collected = page.evaluate(COLLECT_PAGE_JS, {
            "styleProperties": list(STYLE_PROPERTIES),
            "axeViolations": axe_violations,
        })

        # Step 8: accessibility tree, as Playwright's text "aria snapshot".
        aria_snapshot = page.locator("body").aria_snapshot()

        # Step 9: full-page screenshot.
        screenshot_path.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(
            path=str(screenshot_path),
            full_page=True,
            animations="disabled" if options.noise_controls else "allow",
            caret="hide" if options.noise_controls else "initial",
        )

    return RenderResult(
        viewport_name=viewport_name,
        viewport_width=width,
        viewport_height=height,
        screenshot_path=str(screenshot_path),
        aria_snapshot=aria_snapshot,
        elements=[_element_from_json(item) for item in collected["elements"]],
        issues=[_issue_from_json(item) for item in collected["issues"]],
        page_width=int(collected["pageWidth"]),
        page_height=int(collected["pageHeight"]),
    )


def _box_from_json(raw: dict) -> Box:
    return Box(x=float(raw["x"]), y=float(raw["y"]), w=float(raw["w"]), h=float(raw["h"]))


def _element_from_json(raw: dict) -> ElementSnapshot:
    return ElementSnapshot(
        key=raw["key"],
        tag=raw["tag"],
        own_text=raw["ownText"],
        box=_box_from_json(raw["box"]),
        visible=bool(raw["visible"]),
        styles=dict(raw["styles"]),
        attributes=dict(raw["attributes"]),
        is_truncated=bool(raw["isTruncated"]),
        parent_key=raw.get("parentKey"),
    )


def _issue_from_json(raw: dict) -> PageIssue:
    return PageIssue(
        kind=raw["kind"],
        keys=tuple(raw["keys"]),
        box=_box_from_json(raw["box"]),
        detail=raw.get("detail", ""),
        related_keys=tuple(raw.get("relatedKeys", ())),
    )
