"""Hand-picked fault injection: would the tests notice if a check were broken?

Each fault is one realistic bug (a check disabled, a safety rule removed). For
each: copy the repo to a temp dir, apply the one text replacement there, run
the browser tests (not e2e), and record whether any test failed ("killed").
The working tree is never modified.

Usage: python tools/testing/fault_injection.py
Expected: every fault KILLED. A SURVIVED fault means no test protects that code.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
python = sys.executable
collector = "src/ui_sentinel/js/collect_page.js"
render = "src/ui_sentinel/render.py"

FAULTS = [
    ("truncation check disabled", collector,
     "return (clipsX && overflowsX) || (clipsY && overflowsY);", "return false;"),
    ("text box not clipped by overflow", collector,
     "if (!clips(style.overflowX) && !clips(style.overflowY)) continue;", "continue;"),
    ("horizontal overflow check disabled", collector,
     "if (pageWidth > viewportWidth + TRUNCATION_SLACK_PX) {", "if (false) {"),
    ("overlap check disabled", collector,
     "overlapCandidates.push({ a, b, overlap });", ""),
    ("occlusion check disabled", collector,
     "const layer = coverLayer(top, r.element);", "continue;"),
    ("cover not grouped by layer", collector,
     "if (LAYER_POSITIONS.has(window.getComputedStyle(node).position)) return node;", ""),
    ("overlap not deduplicated against occlusion", collector,
     "if (explained) continue;", ""),
    ("axe results not mapped", collector,
     "for (const violation of axeViolations || []) {", "for (const violation of []) {"),
    ("opacity ignored in visibility", collector,
     "parseFloat(style.opacity) > 0 &&", ""),
    ("own text never recorded", collector,
     'if (child.nodeType === Node.TEXT_NODE) text += " " + child.textContent;', ""),
    ("testid not used for keys", collector,
     'if (testId) return "testid=" + testId;', ""),
    ("sandbox allows non-GET requests", render,
     'if request.method != "GET":', "if False:"),
    ("sandbox allows third-party hosts", render,
     'if parsed.scheme in ("http", "https") and parsed.hostname not in allowed_hosts:', "if False:"),
    ("argos stabilization skipped", render,
     "argos_context = stabilize_page(page) if options.noise_controls else None", "argos_context = None"),
    ("Math.random not seeded", render,
     "page.add_init_script(SEEDED_RANDOM_INIT_SCRIPT)", "pass"),
    ("clock not frozen", render,
     "page.clock.set_fixed_time(FROZEN_TIME)", "pass"),
]

results = []
with tempfile.TemporaryDirectory() as temp:
    copy = Path(temp) / "repo"
    copy.mkdir()
    for name in ("src", "tests", "benchmark", "pyproject.toml"):
        source = REPO / name
        (shutil.copytree if source.is_dir() else shutil.copy)(source, copy / name)
    for name, relative, old, new in FAULTS:
        path = copy / relative
        original = path.read_text(encoding="utf-8")
        assert original.count(old) == 1, f"{name}: target text found {original.count(old)} times"
        path.write_text(original.replace(old, new), encoding="utf-8")
        try:
            run = subprocess.run(
                [python, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider", "-m", "browser and not e2e", "tests"],
                cwd=copy, capture_output=True, text=True, encoding="utf-8", errors="replace",
                env={**os.environ, "PYTHONPATH": str(copy / "src")},
            )
            killed = run.returncode != 0
            failing = [line for line in run.stdout.splitlines() if line.startswith("FAILED")]
        finally:
            path.write_text(original, encoding="utf-8")
        results.append((name, killed, failing[:1]))
        print(f"{'KILLED  ' if killed else 'SURVIVED'} {name} {failing[:1]}", flush=True)

survived = [name for name, killed, _ in results if not killed]
print()
print(f"{len(results) - len(survived)}/{len(results)} faults detected; survived: {survived}")
sys.exit(1 if survived else 0)
