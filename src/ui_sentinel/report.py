"""Write a DiffReport to disk as report.json (machine-readable) and report.md (for people)."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from ui_sentinel.models import Finding
from ui_sentinel.pipeline import DiffReport, ViewportDiff


def _finding_to_json(finding: Finding) -> dict:
    return asdict(finding)


def _viewport_to_json(viewport: ViewportDiff) -> dict:
    # Renders are summarized (paths + sizes), not dumped: the full element
    # lists are large and are not needed to read a verdict.
    return {
        "viewport": viewport.viewport_name,
        "seconds": round(viewport.seconds, 3),
        "base_screenshot": viewport.base.screenshot_path,
        "head_screenshot": viewport.head.screenshot_path,
        "diff_image": viewport.diff_image_path,
        "annotated_image": viewport.annotated_image_path,
        "changed_pixel_ratio": round(viewport.changed_pixel_ratio, 6),
        "page_size": {
            "base": [viewport.base.page_width, viewport.base.page_height],
            "head": [viewport.head.page_width, viewport.head.page_height],
        },
        "structure_findings": [_finding_to_json(f) for f in viewport.structure_findings],
        "geometry_findings": [_finding_to_json(f) for f in viewport.geometry_findings],
        "pixel_findings": [_finding_to_json(f) for f in viewport.pixel_findings],
        "unexplained_pixel_findings": [_finding_to_json(f) for f in viewport.unexplained_pixel_findings],
        "aria_diff": viewport.aria_diff,
    }


def report_to_json(report: DiffReport) -> dict:
    return {
        "base": report.base_location,
        "head": report.head_location,
        "noise_controls": report.noise_controls,
        "seconds": round(report.seconds, 3),
        "viewports": [_viewport_to_json(v) for v in report.viewports],
    }


def _markdown_finding_line(finding: Finding) -> str:
    where = ", ".join(finding.keys) if finding.keys else f"region at ({finding.box.x:.0f},{finding.box.y:.0f})"
    return f"- **{finding.kind}** `{where}` ({finding.severity}): {finding.detail}"


def report_to_markdown(report: DiffReport, relative_to: Path) -> str:
    lines = [
        "# UI Sentinel diff report",
        "",
        f"- base: `{report.base_location}`",
        f"- head: `{report.head_location}`",
        f"- noise controls: {'on' if report.noise_controls else 'off'}",
        f"- total time: {report.seconds:.1f}s",
        "",
    ]
    for viewport in report.viewports:
        # Problems first (geometry errors), then other changes, then info-level moves.
        flagged = [f for f in viewport.findings_for("layered") if f.severity != "info"]
        info = [f for f in viewport.findings_for("layered") if f.severity == "info"]
        geometry = [f for f in flagged if f.layer == "geometry"]
        others = [f for f in flagged if f.layer != "geometry"]

        def link(path: str) -> str:
            return Path(path).resolve().relative_to(relative_to.resolve()).as_posix()

        # Images side by side in an HTML table: Markdown has no side-by-side
        # layout, and GitHub / VS Code previews both render this HTML subset.
        # Width is fixed per viewport so a desktop shot does not dwarf a mobile one.
        image_width = 260 if viewport.viewport_name == "desktop" else 200
        # Third panel = the tool's verdict (annotated head), NOT the raw pixel
        # diff: the raw diff also marks content that only moved, plus "ghosts"
        # of where it used to be. It stays available as a link for evidence.
        images = [
            ("base", link(viewport.base.screenshot_path)),
            ("head", link(viewport.head.screenshot_path)),
            ("findings (red = problem, orange = change)", link(viewport.annotated_image_path)),
        ]
        lines += [
            f"## {viewport.viewport_name} ({viewport.base.viewport_width}x{viewport.base.viewport_height})",
            "",
            "<table><tr>",
            *[f'<td align="center"><b>{label}</b><br><a href="{path}"><img src="{path}" width="{image_width}"></a></td>'
              for label, path in images],
            "</tr></table>",
            "",
            f"Raw pixel diff (every changed pixel, including moved content): [{link(viewport.diff_image_path)}]"
            f"({link(viewport.diff_image_path)})",
            "",
            f"### New problems ({len(geometry)})",
            *([_markdown_finding_line(f) for f in geometry] or ["- none"]),
            "",
            f"### Other changes ({len(others)})",
            *([_markdown_finding_line(f) for f in others] or ["- none"]),
            "",
            f"<details><summary>Moved only ({len(info)})</summary>",
            "",
            *([_markdown_finding_line(f) for f in info] or ["- none"]),
            "",
            "</details>",
            "",
        ]
        if viewport.aria_diff:
            lines += ["### Accessibility tree diff", "", "```diff", *viewport.aria_diff, "```", ""]
    return "\n".join(lines)


def write_report(report: DiffReport, out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "report.json"
    markdown_path = out_dir / "report.md"
    json_path.write_text(json.dumps(report_to_json(report), indent=2), encoding="utf-8")
    markdown_path.write_text(report_to_markdown(report, out_dir), encoding="utf-8")
    return json_path, markdown_path
