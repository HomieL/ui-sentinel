"""Turn diff findings + checklist results into verdicts: intended / regression / incomplete.

Deterministic: uses the cached checklist's replay results (verify.py), never an LLM.

Rules (the same ones the benchmark scores against; see evaluation.py):
  1. Geometry-layer findings (truncation, overlap, occlusion, overflow, a11y
     violation) are ALWAYS regressions, even on an element the PR was asked to
     change: "make the button an icon" does not ask for "remove its name".
  2. Any other flagged finding is INTENDED if it lies on the target of a
     check that passed on head at this viewport; otherwise it is a REGRESSION
     (a change nobody asked for).
  3. Every check that failed on head at a viewport it applies to is INCOMPLETE.
  4. A check that already passed on base cannot show the PR did anything; it
     is reported as NOT DISCRIMINATING (a weak check, not a verdict on the PR).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from ui_sentinel.matching import finding_is_on
from ui_sentinel.models import Box, Finding
from ui_sentinel.pipeline import ViewportDiff
from ui_sentinel.verify import CheckResult

Label = Literal["intended", "regression", "incomplete", "not_discriminating"]


@dataclass
class Verdict:
    label: Label
    viewport_name: str
    summary: str
    finding: Finding | None = None
    check: CheckResult | None = None


def _union(boxes: list[Box]) -> Box | None:
    if not boxes:
        return None
    left = min(b.x for b in boxes)
    top = min(b.y for b in boxes)
    right = max(b.x + b.w for b in boxes)
    bottom = max(b.y + b.h for b in boxes)
    return Box(left, top, right - left, bottom - top)


def classify_viewport(viewport: ViewportDiff, checks: list[CheckResult]) -> list[Verdict]:
    here = [c for c in checks if c.viewport_name == viewport.viewport_name]

    # Step 1: where the intended changes are. A passed check's target box on head,
    #   joined with its box on base (a changed element alters pixels in both places).
    intended_areas = [
        _union([b for b in (c.head.target_box, c.base.target_box) if b is not None])
        for c in here if c.satisfied
    ]
    intended_areas = [area for area in intended_areas if area is not None]

    verdicts: list[Verdict] = []

    # Step 2: label every flagged finding of the layered method.
    for finding in viewport.findings_for("layered"):
        if finding.severity == "info":
            continue
        where = ", ".join(finding.keys) or f"region at ({finding.box.x:.0f},{finding.box.y:.0f})"
        if finding.layer == "geometry":
            verdicts.append(Verdict("regression", viewport.viewport_name,
                                    f"{finding.kind} {where}: {finding.detail}", finding=finding))
        elif any(finding_is_on(finding, None, area) for area in intended_areas):
            verdicts.append(Verdict("intended", viewport.viewport_name, f"{finding.kind} {where}", finding=finding))
        else:
            verdicts.append(Verdict("regression", viewport.viewport_name,
                                    f"unrequested {finding.kind} {where}: {finding.detail}", finding=finding))

    # Step 3: requested changes that are not there.
    for check in here:
        if not check.satisfied:
            verdicts.append(Verdict("incomplete", viewport.viewport_name,
                                    f"{check.change_id} {check.description} [{check.target}]: {check.head.message}",
                                    check=check))
        elif not check.discriminating:
            verdicts.append(Verdict("not_discriminating", viewport.viewport_name,
                                    f"{check.change_id} already true before the PR [{check.target}]", check=check))
    return verdicts
