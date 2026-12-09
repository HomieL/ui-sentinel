"""Score the three methods (pixel_only, structural, layered) on the labeled samples.

Phase 1 uses ORACLE intent: the label file says which elements the PR was
supposed to change. A finding on an intended element counts as "intended",
not as a problem. Phase 2 replaces the oracle with the LLM-compiled checklist,
and the difference between the two runs measures what the compiler costs us.

Scoring rules (one place, so they can be quoted in the write-up):

1. A finding is "on" an element when the finding names the element's key,
   or at least MATCH_SHARE of the finding's area lies inside the element's box.
2. Only flagged findings are scored (severity != "info").
3. A finding is EXPLAINED BY INTENT when it is on an intended element.
   Geometry-layer findings (truncation, overlap, occlusion, overflow,
   unnamed control) are never explained by intent: they are defects even
   when they occur on the element the PR was asked to change.
4. A finding that is not explained and is on a labeled regression element
   at that viewport is a HIT. Otherwise it is a FALSE POSITIVE.
5. Recall = labeled (regression, viewport) pairs with at least one hit
   / all labeled (regression, viewport) pairs.
"""

from __future__ import annotations

import json
import statistics
from dataclasses import dataclass, field
from pathlib import Path

from playwright.sync_api import sync_playwright

from ui_sentinel.benchmark import Sample, build_head
from ui_sentinel.matching import MATCH_SHARE, finding_is_on  # noqa: F401 (re-exported)
from ui_sentinel.models import Box, Finding, RenderResult
from ui_sentinel.pipeline import METHODS, DiffReport, run_diff
from ui_sentinel.render import VIEWPORTS, RenderOptions
from ui_sentinel.report import write_report



def element_box(key: str, head: RenderResult, base: RenderResult) -> Box | None:
    """Where an element is: the bounding box of its base and head boxes (where visible).

    Both, because a change to an element alters pixels where it was and where it is now
    (e.g. a button that got narrower leaves changed pixels outside its new box).
    """
    boxes = [
        element.box
        for render in (head, base)
        for element in render.elements
        if element.key == key and element.visible
    ]
    if not boxes:
        return None
    left = min(box.x for box in boxes)
    top = min(box.y for box in boxes)
    right = max(box.x + box.w for box in boxes)
    bottom = max(box.y + box.h for box in boxes)
    return Box(left, top, right - left, bottom - top)


@dataclass
class ScoredFinding:
    finding: Finding
    outcome: str  # "intended" | "hit" | "false_positive"
    matched: str = ""  # element key of the intended element or regression it was matched to


@dataclass
class SampleScore:
    sample_id: str
    is_clean: bool
    seconds: float
    # method -> list of (regression element, viewport) pairs that were hit
    hits: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    expected: list[tuple[str, str]] = field(default_factory=list)
    # method -> scored flagged findings
    scored: dict[str, list[ScoredFinding]] = field(default_factory=dict)

    def false_positives(self, method: str) -> list[ScoredFinding]:
        return [s for s in self.scored[method] if s.outcome == "false_positive"]


def score_sample(sample: Sample, report: DiffReport) -> SampleScore:
    score = SampleScore(sample_id=sample.sample_id, is_clean=sample.is_clean, seconds=report.seconds)
    for regression in sample.regressions:
        for viewport_name in regression.viewports:
            score.expected.append((regression.element, viewport_name))

    for method in METHODS:
        score.hits[method] = []
        score.scored[method] = []
        for viewport in report.viewports:
            # Step 1: boxes of intended elements and of labeled regressions at this viewport.
            intended = [(key, element_box(key, viewport.head, viewport.base)) for key in sample.intended_elements]
            regressions_here = [
                (r.element, element_box(r.element, viewport.head, viewport.base))
                for r in sample.regressions if viewport.viewport_name in r.viewports
            ]
            # Step 2: score each flagged finding.
            for finding in viewport.findings_for(method):
                if finding.severity == "info":
                    continue
                explained_by = next(
                    (key for key, box in intended if finding.layer != "geometry" and finding_is_on(finding, key, box)),
                    None,
                )
                if explained_by is not None:
                    score.scored[method].append(ScoredFinding(finding, "intended", explained_by))
                    continue
                hit = next((key for key, box in regressions_here if finding_is_on(finding, key, box)), None)
                if hit is not None:
                    score.scored[method].append(ScoredFinding(finding, "hit", hit))
                    pair = (hit, viewport.viewport_name)
                    if pair not in score.hits[method]:
                        score.hits[method].append(pair)
                else:
                    score.scored[method].append(ScoredFinding(finding, "false_positive"))
    return score


def summarize(scores: list[SampleScore]) -> dict:
    """Aggregate metrics per method."""
    summary = {}
    expected_total = sum(len(s.expected) for s in scores)
    clean_scores = [s for s in scores if s.is_clean]
    for method in METHODS:
        hit_total = sum(len(s.hits[method]) for s in scores)
        fp_total = sum(len(s.false_positives(method)) for s in scores)
        summary[method] = {
            "recall": hit_total / expected_total if expected_total else None,
            "hits": hit_total,
            "expected": expected_total,
            "false_positive_findings": fp_total,
            "false_positive_findings_on_clean_prs": sum(len(s.false_positives(method)) for s in clean_scores),
            "clean_prs_flagged": sum(1 for s in clean_scores if s.false_positives(method)),
            "clean_prs": len(clean_scores),
        }
    summary["seconds_per_sample"] = {
        "mean": statistics.mean(s.seconds for s in scores) if scores else None,
        "max": max(s.seconds for s in scores) if scores else None,
        "note": "3 viewports x 2 renders + diffs, one local machine, browser reused",
    }
    return summary


def _scores_to_markdown(scores: list[SampleScore], summary: dict) -> str:
    lines = ["# Phase-1 benchmark results", "",
             "Oracle intent (labels say which elements were meant to change). See evaluation.py for scoring rules.", "",
             "| Method | Recall | False-positive findings (all PRs) | Clean PRs flagged |",
             "|---|---|---|---|"]
    for method in METHODS:
        m = summary[method]
        lines.append(f"| {method} | {m['hits']}/{m['expected']} ({m['recall']:.0%}) | {m['false_positive_findings']} "
                     f"| {m['clean_prs_flagged']}/{m['clean_prs']} |")
    lines += ["", f"Mean time per sample: {summary['seconds_per_sample']['mean']:.1f}s "
                  f"(max {summary['seconds_per_sample']['max']:.1f}s; {summary['seconds_per_sample']['note']})", "",
              "## Per sample", "",
              "| Sample | Expected | " + " | ".join(f"{m} hits / FP" for m in METHODS) + " |",
              "|---|---|" + "---|" * len(METHODS)]
    for s in scores:
        cells = [f"{len(s.hits[m])} / {len(s.false_positives(m))}" for m in METHODS]
        lines.append(f"| {s.sample_id} | {len(s.expected)} | " + " | ".join(cells) + " |")
    lines += ["", "## False positives (layered)", ""]
    for s in scores:
        for scored in s.false_positives("layered"):
            f = scored.finding
            lines.append(f"- {s.sample_id} [{f.viewport_name}] {f.layer}/{f.kind} {', '.join(f.keys)}: {f.detail}")
    return "\n".join(lines) + "\n"


def run_evaluation(samples: list[Sample], out_dir: Path, options: RenderOptions = RenderOptions()) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    scores: list[SampleScore] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            for sample in samples:
                # Step 1: (re)build head from base + edits so it always matches sample.json.
                build_head(sample)
                sample_out = out_dir / sample.sample_id
                # Step 2: run the pipeline once; all three methods are read from the same run.
                report = run_diff(str(sample.base_path), str(sample.head_path), sample_out,
                                  tuple(VIEWPORTS), options, browser=browser)
                write_report(report, sample_out)
                scores.append(score_sample(sample, report))
                print(f"  {sample.sample_id}: {report.seconds:.1f}s")
        finally:
            browser.close()

    summary = summarize(scores)
    per_sample = [
        {
            "sample": s.sample_id,
            "clean": s.is_clean,
            "expected": s.expected,
            "seconds": round(s.seconds, 3),
            "methods": {
                m: {
                    "hits": s.hits[m],
                    "false_positives": [
                        {"viewport": x.finding.viewport_name, "layer": x.finding.layer, "kind": x.finding.kind,
                         "keys": list(x.finding.keys), "detail": x.finding.detail}
                        for x in s.false_positives(m)
                    ],
                }
                for m in METHODS
            },
        }
        for s in scores
    ]
    (out_dir / "results.json").write_text(json.dumps({"summary": summary, "samples": per_sample}, indent=2),
                                         encoding="utf-8")
    (out_dir / "results.md").write_text(_scores_to_markdown(scores, summary), encoding="utf-8")
    return summary
