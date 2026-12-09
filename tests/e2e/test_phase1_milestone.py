"""End-to-end test for the Phase-1 milestone (M1 + M2).

Runs the real CLI (real Chromium, real files, all layers) and checks the
claims the README makes about Phase 1. If a later change breaks one of these
claims, this test fails, and the README numbers must be re-measured.

Run only these:  pytest -m e2e
"""

import json
from pathlib import Path

import pytest

from ui_sentinel.cli import main

pytestmark = [pytest.mark.e2e, pytest.mark.browser]

REPO = Path(__file__).resolve().parents[2]
BASE_PAGE = REPO / "benchmark" / "pages" / "product.html"
SAMPLES = REPO / "benchmark" / "samples"
NOISY_PAGE = REPO / "benchmark" / "noise" / "noisy-page.html"


def test_cli_diff_reports_the_mobile_price_truncation_and_nothing_on_desktop(tmp_path):
    # Step 1: build the head page of sample 001 through the normal eval path's helper.
    from ui_sentinel.benchmark import build_head, load_sample

    sample = load_sample(SAMPLES / "001-buy-blue-price-truncated")
    head = build_head(sample)

    # Step 2: run the CLI exactly as a user would.
    exit_code = main(["diff", str(BASE_PAGE), str(head), "--out", str(tmp_path)])
    assert exit_code == 0

    # Step 3: the report files exist and say what we expect.
    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert (tmp_path / "report.md").exists()
    by_viewport = {v["viewport"]: v for v in report["viewports"]}
    mobile_problems = {(f["kind"], tuple(f["keys"])) for f in by_viewport["mobile"]["geometry_findings"]}
    assert ("text_truncated", ("testid=price",)) in mobile_problems
    assert by_viewport["desktop"]["geometry_findings"] == []
    # Evidence images were written for every viewport.
    for viewport in by_viewport.values():
        for key in ("base_screenshot", "head_screenshot", "diff_image", "annotated_image"):
            assert Path(viewport[key]).exists()


def test_cli_eval_reproduces_the_phase1_claims(tmp_path):
    exit_code = main(["eval", "--samples", str(SAMPLES), "--out", str(tmp_path)])
    assert exit_code == 0
    summary = json.loads((tmp_path / "results.json").read_text(encoding="utf-8"))["summary"]

    # Claim 1: the layered method finds every labeled regression.
    assert summary["layered"]["hits"] == summary["layered"]["expected"]
    # Claim 2: neither structural nor layered flags a clean PR.
    assert summary["layered"]["clean_prs_flagged"] == 0
    assert summary["structural"]["clean_prs_flagged"] == 0
    # Claim 3: the pixel-only baseline finds fewer regressions and raises more false positives.
    assert summary["pixel_only"]["hits"] < summary["layered"]["hits"]
    assert summary["pixel_only"]["false_positive_findings"] > summary["layered"]["false_positive_findings"]


def test_cli_noise_controls_remove_all_false_positives_on_the_noisy_page(tmp_path):
    exit_code = main(["noise", str(NOISY_PAGE), "--runs", "5", "--out", str(tmp_path)])
    assert exit_code == 0
    results = json.loads((tmp_path / "noise-results.json").read_text(encoding="utf-8"))
    on = results["configs"]["controls_on"]
    off = results["configs"]["controls_off"]
    assert on["pixel"]["runs_with_false_positive"] == 0
    assert on["structural"]["runs_with_false_positive"] == 0
    # Sanity check that the page really is noisy without controls.
    assert off["pixel"]["runs_with_false_positive"] > 0
