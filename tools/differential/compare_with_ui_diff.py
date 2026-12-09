"""Differential test: run ui-diff and UI Sentinel on the same benchmark samples and compare.

Why: our tests check our code against OUR expectations. ui-diff is an
independent implementation (different author, different heuristics) of the
same kind of "new problem on head" checks. Where the two disagree, at least
one of them is wrong; each disagreement is then settled by looking at the
screenshots, which is the real oracle.

What is compared: problem detectors only, i.e. our geometry + axe layer vs
ui-diff's issues (textClipping, overlap, pageOverflow, offscreen, tapTargets,
a11y). Neither tool knows the PR's intent here.

Setup (one time; nothing is installed into this project):
  git clone https://github.com/davidamunga/ui-diff <somewhere>
  UI_DIFF_HOME=<tools dir> bash <somewhere>/skills/ui-diff/scripts/setup.sh

Run:
  UI_DIFF_HOME=<tools dir> python tools/differential/compare_with_ui_diff.py \
      --ui-diff <somewhere>/skills/ui-diff/scripts --out runs/differential
"""

from __future__ import annotations

import argparse
import functools
import json
import os
import shutil
import subprocess
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import sync_playwright

from ui_sentinel.benchmark import build_head, load_samples
from ui_sentinel.evaluation import MATCH_SHARE, element_box
from ui_sentinel.models import Box
from ui_sentinel.pipeline import run_diff
from ui_sentinel.render import VIEWPORTS, FROZEN_TIME

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def serve(directory: Path) -> tuple[ThreadingHTTPServer, int]:
    """Serve `directory` on 127.0.0.1 at a free port, in a background thread."""
    handler = functools.partial(QuietHandler, directory=str(directory))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1]


def ui_diff_capture(scripts: Path, url: str, out: Path, work_dir: Path) -> list[dict]:
    """Run ui-diff's capture.cjs for one site; return its manifest entries."""
    viewports = ",".join(f"{name}:{w}x{h}" for name, (w, h) in VIEWPORTS.items())
    subprocess.run(
        ["node", str(scripts / "capture.cjs"), "--url", url, "--out", str(out), "--routes", "/",
         "--viewports", viewports, "--time", str(int(FROZEN_TIME.timestamp() * 1000))],
        cwd=work_dir, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    return json.loads((out / "manifest.json").read_text(encoding="utf-8"))


def ui_diff_new_issues(base_issues: Path, head_issues: Path) -> list[dict]:
    result = subprocess.run(["node", str(HERE / "ui_diff_new_issues.cjs"), str(base_issues), str(head_issues)],
                            check=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return json.loads(result.stdout)


def on_element(box: Box, element: Box | None) -> bool:
    """Same matching rule as evaluation.finding_is_on (box part)."""
    if element is None or box.area == 0:
        return False
    return box.intersection_area(element) / box.area >= MATCH_SHARE


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ui-diff", type=Path, required=True, help="path to ui-diff's skills/ui-diff/scripts")
    parser.add_argument("--samples", type=Path, default=REPO / "benchmark" / "samples")
    parser.add_argument("--out", type=Path, default=REPO / "runs" / "differential")
    args = parser.parse_args()
    # Absolute paths: ui-diff runs with its own working directory (cwd=sample_out).
    args.out = args.out.resolve()
    args.ui_diff = args.ui_diff.resolve()
    if "UI_DIFF_HOME" not in os.environ:
        parser.error("set UI_DIFF_HOME to the directory setup.sh installed ui-diff's tools into")

    args.out.mkdir(parents=True, exist_ok=True)
    rows = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for sample in load_samples(args.samples):
            build_head(sample)
            sample_out = args.out / sample.sample_id
            shutil.rmtree(sample_out, ignore_errors=True)

            # Step 1: ui-diff needs a running site; serve base and head as index.html of two dirs.
            sites = {}
            for side, source in (("base", sample.base_path), ("head", sample.head_path)):
                site = sample_out / f"site-{side}"
                site.mkdir(parents=True)
                shutil.copy(source, site / "index.html")
                sites[side] = site
            base_server, base_port = serve(sites["base"])
            head_server, head_port = serve(sites["head"])
            try:
                base_manifest = ui_diff_capture(args.ui_diff, f"http://127.0.0.1:{base_port}",
                                                sample_out / "ui-diff-before", sample_out)
                ui_diff_capture(args.ui_diff, f"http://127.0.0.1:{head_port}", sample_out / "ui-diff-after", sample_out)
            finally:
                base_server.shutdown()
                head_server.shutdown()

            # Step 2: our pipeline on the same pages (file URLs; same viewports, same frozen time).
            ours = run_diff(str(sample.base_path), str(sample.head_path), sample_out / "ours",
                            tuple(VIEWPORTS), browser=browser)
            ours_by_viewport = {v.viewport_name: v for v in ours.viewports}

            # Step 3: per viewport, which labeled regressions does each tool hit, and what else does it report?
            for entry in base_manifest:
                viewport_name = entry.get("viewport")
                if viewport_name not in ours_by_viewport:
                    continue
                file = entry["file"]
                ui_new = ui_diff_new_issues(
                    sample_out / "ui-diff-before" / file.replace(".png", ".issues.json"),
                    sample_out / "ui-diff-after" / file.replace(".png", ".issues.json"),
                )
                vd = ours_by_viewport[viewport_name]
                our_new = vd.geometry_findings
                labeled = [(r.element, element_box(r.element, vd.head, vd.base))
                           for r in sample.regressions if viewport_name in r.viewports]
                intended = [element_box(k, vd.head, vd.base) for k in sample.intended_elements]

                def judge(box: Box, keys: tuple[str, ...] = ()) -> str:
                    for key, element in labeled:
                        if key in keys or on_element(box, element):
                            return f"hit:{key}"
                    if any(on_element(box, element) for element in intended):
                        return "on-intended-element"
                    return "unlabeled"

                ui_rows = [{"type": i["type"] + (":" + i["rule"] if i.get("rule") else ""),
                            "verdict": judge(Box(*i["box"])) if i.get("box") else "no-box",
                            "detail": i.get("line") or i.get("help") or json.dumps(i.get("detail", ""))}
                           for i in ui_new]
                our_rows = [{"type": f.kind + (":" + f.keys[1] if f.kind == "a11y_violation" else ""),
                             "verdict": judge(f.box, f.keys), "detail": f.detail}
                            for f in our_new]
                rows.append({
                    "sample": sample.sample_id, "viewport": viewport_name,
                    "labeled": [key for key, _ in labeled],
                    "ui_diff_hits": sorted({r["verdict"][4:] for r in ui_rows if r["verdict"].startswith("hit:")}),
                    "ours_hits": sorted({r["verdict"][4:] for r in our_rows if r["verdict"].startswith("hit:")}),
                    "ui_diff": ui_rows, "ours": our_rows,
                })
            print(f"  {sample.sample_id}: done", flush=True)
        browser.close()

    (args.out / "differential.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")

    # Step 4: a readable digest of agreements and disagreements.
    lines = ["# Differential test: UI Sentinel vs ui-diff", "",
             "| Sample | Viewport | Labeled | ui-diff hits | ours hits | ui-diff other | ours other |",
             "|---|---|---|---|---|---|---|"]
    for r in rows:
        ui_other = [x["type"] + "(" + x["verdict"] + ")" for x in r["ui_diff"] if not x["verdict"].startswith("hit:")]
        our_other = [x["type"] + "(" + x["verdict"] + ")" for x in r["ours"] if not x["verdict"].startswith("hit:")]
        lines.append(f"| {r['sample']} | {r['viewport']} | {', '.join(r['labeled']) or '-'} | "
                     f"{', '.join(r['ui_diff_hits']) or '-'} | {', '.join(r['ours_hits']) or '-'} | "
                     f"{'; '.join(ui_other) or '-'} | {'; '.join(our_other) or '-'} |")
    (args.out / "differential.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"results: {args.out / 'differential.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
