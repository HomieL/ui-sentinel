"""Noise experiment: how often does an UNCHANGED page look changed?

Method:
  1. Render the same page N times with noise controls OFF, and N times ON.
  2. Compare every run against the first run of the same configuration.
  3. Any flagged difference is, by construction, a false positive (nothing changed).

Reported per configuration and per layer: the share of comparisons with at
least one false positive, and the mean number of false-positive findings.
"""

from __future__ import annotations

import json
import statistics
from pathlib import Path

from playwright.sync_api import sync_playwright

from ui_sentinel.diff_pixels import diff_screenshots
from ui_sentinel.diff_structure import diff_elements, diff_issues
from ui_sentinel.render import RenderOptions, render_page


def run_noise_experiment(page_location: str, runs: int, viewport_name: str, out_dir: Path) -> dict:
    if runs < 2:
        raise ValueError("need at least 2 runs to compare")
    out_dir.mkdir(parents=True, exist_ok=True)
    results: dict = {"page": page_location, "runs": runs, "viewport": viewport_name, "configs": {}}

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            for noise_controls in (False, True):
                config_name = "controls_on" if noise_controls else "controls_off"
                options = RenderOptions(noise_controls=noise_controls)
                # Step 1: render N times. Screenshots overwrite each other except the reference (run 0).
                reference = render_page(browser, page_location, viewport_name,
                                        out_dir / f"{config_name}-run0.png", options)
                pixel_counts: list[int] = []
                structure_counts: list[int] = []
                for run_index in range(1, runs):
                    current = render_page(browser, page_location, viewport_name,
                                          out_dir / f"{config_name}-current.png", options)
                    # Step 2: compare with the reference using the real diff layers.
                    structural = diff_elements(reference.elements, current.elements, viewport_name) + \
                        diff_issues(reference.issues, current.issues, viewport_name)
                    flagged_structural = [f for f in structural if f.severity != "info"]
                    # Keep the first diff image of each config as evidence; skip the rest to save disk.
                    diff_path = out_dir / f"{config_name}-diff-run1.png" if run_index == 1 else None
                    pixels = diff_screenshots(reference.screenshot_path, current.screenshot_path, diff_path)
                    pixel_counts.append(len(pixels.regions))
                    structure_counts.append(len(flagged_structural))

                comparisons = runs - 1
                # Step 3: summarize.
                results["configs"][config_name] = {
                    "comparisons": comparisons,
                    "pixel": {
                        "runs_with_false_positive": sum(1 for c in pixel_counts if c > 0),
                        "false_positive_rate": sum(1 for c in pixel_counts if c > 0) / comparisons,
                        "mean_regions": statistics.mean(pixel_counts),
                    },
                    "structural": {
                        "runs_with_false_positive": sum(1 for c in structure_counts if c > 0),
                        "false_positive_rate": sum(1 for c in structure_counts if c > 0) / comparisons,
                        "mean_findings": statistics.mean(structure_counts),
                    },
                }
                print(f"  {config_name}: pixel FP rate "
                      f"{results['configs'][config_name]['pixel']['false_positive_rate']:.0%}, structural FP rate "
                      f"{results['configs'][config_name]['structural']['false_positive_rate']:.0%}")
        finally:
            browser.close()

    (out_dir / "noise-results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    return results
