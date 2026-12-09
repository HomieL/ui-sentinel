"""The full per-PR check: diff + compiled intent + replayed checklist + verdicts.

  1. run_diff                 render base/head at every viewport, all diff layers   (no LLM)
  2. compile_intent           intent -> Checklist, cached                            (1 LLM call on a cache miss, else 0)
  3. verify_checklist         replay every check with Playwright on head and base    (no LLM)
  4. classify_viewport        findings + check results -> verdicts                    (no LLM)

Passing `checklist=` skips step 2 entirely (hand-written checklists, tests).
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from playwright.sync_api import Browser, sync_playwright

from ui_sentinel.checklist import Checklist, normalize
from ui_sentinel.classify import Verdict, classify_viewport
from ui_sentinel.compiler import CompileResult, compile_intent, summarize_page
from ui_sentinel.pipeline import DiffReport, run_diff
from ui_sentinel.render import VIEWPORTS, RenderOptions
from ui_sentinel.report import write_report
from ui_sentinel.verify import CheckResult, verify_checklist

DEFAULT_CACHE_DIR = Path(".ui-sentinel-cache") / "checklists"


@dataclass
class CheckRun:
    intent: str
    diff: DiffReport
    checklist: Checklist
    compile: CompileResult | None      # None when a checklist was supplied
    checks: list[CheckResult]
    verdicts: list[Verdict]
    seconds: float
    timings: dict[str, float] = field(default_factory=dict)

    @property
    def llm_calls(self) -> int:
        return 0 if self.compile is None or self.compile.cache_hit else 1

    def count(self, label: str) -> int:
        return sum(1 for v in self.verdicts if v.label == label)


def run_check(
    base_location: str,
    head_location: str,
    intent: str,
    out_dir: Path,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    checklist: Checklist | None = None,
    client: Any = None,
    viewport_names: tuple[str, ...] = tuple(VIEWPORTS),
    options: RenderOptions = RenderOptions(),
    browser: Browser | None = None,
) -> CheckRun:
    started = time.perf_counter()
    timings: dict[str, float] = {}

    def run_all(active: Browser) -> CheckRun:
        # Step 1: diff (all layers).
        t = time.perf_counter()
        diff = run_diff(base_location, head_location, out_dir, viewport_names, options, browser=active)
        timings["diff"] = time.perf_counter() - t

        # Step 2: checklist, compiled from the intent against the base page (desktop, or the first viewport).
        t = time.perf_counter()
        compile_result = None
        if checklist is None:
            reference = next((v for v in diff.viewports if v.viewport_name == "desktop"), diff.viewports[0])
            compile_result = compile_intent(intent, summarize_page(reference.base), cache_dir, client=client)
            active_checklist = compile_result.checklist
        else:
            active_checklist = normalize(checklist)
        timings["compile"] = time.perf_counter() - t

        # Step 3: replay the checklist on head and base.
        t = time.perf_counter()
        checks = verify_checklist(active, base_location, head_location, active_checklist, viewport_names, options)
        timings["verify"] = time.perf_counter() - t

        # Step 4: verdicts.
        verdicts = [v for viewport in diff.viewports for v in classify_viewport(viewport, checks)]
        return CheckRun(intent=intent, diff=diff, checklist=active_checklist, compile=compile_result,
                        checks=checks, verdicts=verdicts, seconds=0.0, timings=timings)

    if browser is not None:
        result = run_all(browser)
    else:
        with sync_playwright() as playwright:
            owned = playwright.chromium.launch()
            try:
                result = run_all(owned)
            finally:
                owned.close()
    result.seconds = time.perf_counter() - started
    return result


def verdicts_to_json(run: CheckRun) -> dict:
    """Machine-readable verdicts. Deliberately free of timings and paths, so two replays can be compared byte for byte."""
    return {
        "intent": run.intent,
        "checklist": run.checklist.model_dump(),
        "checks": [{"id": c.change_id, "viewport": c.viewport_name, "target": c.target,
                    "satisfied": c.satisfied, "discriminating": c.discriminating, "message": c.head.message}
                   for c in run.checks],
        "verdicts": [{"label": v.label, "viewport": v.viewport_name, "summary": v.summary} for v in run.verdicts],
    }


def write_check_report(run: CheckRun, out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    write_report(run.diff, out_dir)  # the per-viewport evidence (screenshots, findings), linked below

    json_path = out_dir / "verdicts.json"
    json_path.write_text(json.dumps(verdicts_to_json(run), indent=2), encoding="utf-8")

    compile_line = "checklist supplied (no LLM call)"
    if run.compile is not None:
        compile_line = (f"checklist from cache (0 LLM calls)" if run.compile.cache_hit else
                        f"checklist compiled by {run.compile.model}: 1 LLM call, {run.compile.input_tokens} in / "
                        f"{run.compile.output_tokens} out tokens"
                        + (f", ${run.compile.cost_usd:.4f}" if run.compile.cost_usd is not None else ""))
    lines = [
        "# UI Sentinel verdict", "",
        f"**Intent:** {run.intent}", "",
        f"- {run.count('regression')} regression(s), {run.count('incomplete')} incomplete requirement(s), "
        f"{run.count('intended')} intended change(s)",
        f"- {compile_line}",
        f"- total {run.seconds:.1f}s; evidence per viewport: [report.md](report.md)", "",
    ]
    for label, title in (("regression", "Regressions"), ("incomplete", "Incomplete"),
                         ("intended", "Intended changes"), ("not_discriminating", "Weak checks (already true before the PR)")):
        chosen = [v for v in run.verdicts if v.label == label]
        lines += [f"## {title} ({len(chosen)})", ""]
        lines += [f"- [{v.viewport_name}] {v.summary}" for v in chosen] or ["- none"]
        lines.append("")
    if run.checklist.unverifiable:
        lines += ["## Not checkable from the intent", ""]
        lines += [f"- {u.requirement}: {u.reason}" for u in run.checklist.unverifiable]
        lines.append("")
    lines += ["## Checklist", "", "| id | requirement | target | check | viewports |", "|---|---|---|---|---|"]
    for change in run.checklist.expected_changes:
        c = change.check
        spec = c.kind + (f" {c.property}" if c.property else "") + (f" = {c.value}" if c.value is not None else "")
        lines.append(f"| {change.id} | {change.description} | {change.target.describe()} | {spec} | "
                     f"{', '.join(change.viewports)} |")
    markdown_path = out_dir / "verdict.md"
    markdown_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return json_path, markdown_path
