"""Import real-world pages for the benchmark: Bootstrap's official examples (MIT).

Why these: they are the layouts thousands of real sites start from (pricing,
checkout, product, album), plain HTML + CSS, with almost no data-testid/id
attributes, unlike the synthetic page, which was written with our matcher in mind.

What the import does, and why:
  Step 1. Download the pinned release zip and check its sha256, so the pages are
          exactly reproducible (same bytes, every time).
  Step 2. Make each page self-contained: inline the stylesheets, turn local
          images into data: URIs. Then a page is one file, can be copied next to
          a sample's head.html, and renders without any network request.
  Step 3. Drop the <script> tags. They only drive the theme switcher and the
          collapsed mobile menu (interaction), and a script is one more source
          of render noise. The rendered layout does not depend on them.
          Also drop the theme-switcher widget itself: without its script it is a
          dead button, fixed to the bottom-right corner, that covers page content
          on mobile and would muddy every label near it.
  Step 4. Write benchmark/pages/bootstrap/<name>.html and the upstream LICENSE.

Usage: python tools/benchmark/import_bootstrap_examples.py
"""

from __future__ import annotations

import base64
import hashlib
import io
import re
import urllib.request
import zipfile
from pathlib import Path

VERSION = "5.3.9"
ZIP_URL = f"https://github.com/twbs/bootstrap/releases/download/v{VERSION}/bootstrap-{VERSION}-examples.zip"
ZIP_SHA256 = "31ea55ec6e765c6be3da03401080a91d2c7427133c9148f92b66dcc7bb9d8ba1"
LICENSE_URL = f"https://raw.githubusercontent.com/twbs/bootstrap/v{VERSION}/LICENSE"
PAGES = ["pricing", "checkout", "product", "album"]

REPO = Path(__file__).resolve().parents[2]
OUT = REPO / "benchmark" / "pages" / "bootstrap"
ROOT = f"bootstrap-{VERSION}-examples/"

STYLESHEET = re.compile(r"<link\s+href=\"([^\"]+\.css)\"\s+rel=\"stylesheet\"\s*/?>")
IMAGE = re.compile(r'(<img\b[^>]*\bsrc=")(\.\./[^"]+|[^":/]+\.(?:svg|png|jpg))(")')
SCRIPT = re.compile(r"<script\b[^>]*>.*?</script>\s*", re.DOTALL)
THEME_TOGGLE = re.compile(r'<div\s+class="dropdown position-fixed[^"]*bd-mode-toggle"\s*>.*?</ul>\s*</div>\s*', re.DOTALL)
MIME = {".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg"}


def fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read()


def resolve(page: str, relative: str) -> str:
    """'../assets/x.css' seen from '<root>pricing/' -> '<root>assets/x.css'."""
    parts = (ROOT + page + "/" + relative).split("/")
    out: list[str] = []
    for part in parts:
        if part == "..":
            out.pop()
        elif part not in ("", "."):
            out.append(part)
    return "/".join(out)


def make_self_contained(page: str, html: str, archive: zipfile.ZipFile) -> str:
    def inline_css(match: re.Match) -> str:
        css = archive.read(resolve(page, match.group(1))).decode("utf-8")
        # A sourceMappingURL would make the browser try to fetch the .map file.
        css = re.sub(r"/\*# sourceMappingURL=.*?\*/", "", css)
        return f"<style>/* inlined from {match.group(1)} */\n{css}\n</style>"

    def inline_image(match: re.Match) -> str:
        path = resolve(page, match.group(2))
        data = base64.b64encode(archive.read(path)).decode("ascii")
        return f"{match.group(1)}data:{MIME[Path(path).suffix]};base64,{data}{match.group(3)}"

    html = STYLESHEET.sub(inline_css, html)
    html = IMAGE.sub(inline_image, html)
    html = SCRIPT.sub("", html)
    html, removed = THEME_TOGGLE.subn("", html)
    if removed != 1:
        raise SystemExit(f"{page}: expected exactly one theme toggle, found {removed}")
    return html


def main() -> int:
    # Step 1: pinned bytes.
    blob = fetch(ZIP_URL)
    digest = hashlib.sha256(blob).hexdigest()
    if digest != ZIP_SHA256:
        raise SystemExit(f"sha256 mismatch: got {digest}, expected {ZIP_SHA256}")
    archive = zipfile.ZipFile(io.BytesIO(blob))

    OUT.mkdir(parents=True, exist_ok=True)
    for page in PAGES:
        # Steps 2-3.
        html = archive.read(f"{ROOT}{page}/index.html").decode("utf-8")
        html = make_self_contained(page, html, archive)
        # Anything that still LOADS a local file (src=, <link href=>) would fail and change the
        # render: refuse. Plain <a href> links load nothing and are left alone.
        leftovers = re.findall(r'\bsrc="(?!data:|https?:)([^"]+)"', html)
        leftovers += re.findall(r'<link\b[^>]*\bhref="(?!data:|https?:)([^"]+)"', html)
        if leftovers:
            raise SystemExit(f"{page}: unresolved local references {leftovers}")
        header = (f"<!-- Bootstrap v{VERSION} example '{page}', (c) The Bootstrap Authors, MIT License "
                  f"(see LICENSE). Imported by tools/benchmark/import_bootstrap_examples.py: stylesheets and "
                  f"images inlined, scripts and the theme-toggle widget removed. -->\n")
        (OUT / f"{page}.html").write_text(header + html, encoding="utf-8", newline="\n")
        print(f"wrote {OUT / (page + '.html')} ({len(html) // 1024} KiB)")
    # Step 4.
    (OUT / "LICENSE").write_bytes(fetch(LICENSE_URL))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
