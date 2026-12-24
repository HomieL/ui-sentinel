"""Command-line entry point.

  ui-sentinel diff  BASE HEAD [--out DIR] [--viewports desktop,mobile] [--no-noise-controls]
  ui-sentinel check BASE HEAD (--intent TEXT | --intent-file F) [--checklist F] [--cache-dir DIR] [--out DIR]
  ui-sentinel eval  [--samples benchmark/samples] [--out runs/eval]
  ui-sentinel noise PAGE [--runs 100] [--viewport desktop] [--out runs/noise]

BASE / HEAD / PAGE can be a local file path or an http(s) URL.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ui_sentinel.render import VIEWPORTS, RenderOptions


def _parse_viewports(text: str) -> tuple[str, ...]:
    names = tuple(name.strip() for name in text.split(",") if name.strip())
    unknown = [name for name in names if name not in VIEWPORTS]
    if unknown:
        raise argparse.ArgumentTypeError(f"unknown viewport(s) {unknown}; choose from {list(VIEWPORTS)}")
    return names


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ui-sentinel")
    commands = parser.add_subparsers(dest="command", required=True)

    diff_parser = commands.add_parser("diff", help="diff two versions of a page")
    diff_parser.add_argument("base")
    diff_parser.add_argument("head")
    diff_parser.add_argument("--out", type=Path, default=Path("runs/diff"))
    diff_parser.add_argument("--viewports", type=_parse_viewports, default=tuple(VIEWPORTS))
    diff_parser.add_argument("--no-noise-controls", action="store_true")

    check_parser = commands.add_parser("check", help="check a PR against its intent: regressions + incomplete changes")
    check_parser.add_argument("base")
    check_parser.add_argument("head")
    intent_source = check_parser.add_mutually_exclusive_group(required=True)
    intent_source.add_argument("--intent", help="the PR's intent (description) as text")
    intent_source.add_argument("--intent-file", type=Path, help="file containing the PR's intent")
    check_parser.add_argument("--checklist", type=Path,
                              help="use this checklist JSON instead of compiling the intent (no LLM call)")
    check_parser.add_argument("--cache-dir", type=Path, default=Path(".ui-sentinel-cache/checklists"))
    check_parser.add_argument("--out", type=Path, default=Path("runs/check"))
    check_parser.add_argument("--viewports", type=_parse_viewports, default=tuple(VIEWPORTS))

    commands.add_parser("init-db", help="create the service's tables and the job queue schema")
    serve_parser = commands.add_parser("serve", help="run the HTTP API")
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8000)
    worker_parser = commands.add_parser("worker", help="run check jobs from the queue")
    worker_parser.add_argument("--concurrency", type=int, default=2, help="jobs (browsers) run in parallel")

    eval_parser = commands.add_parser("eval", help="score methods on the labeled benchmark samples")
    eval_parser.add_argument("--samples", type=Path, default=Path("benchmark/samples"))
    eval_parser.add_argument("--out", type=Path, default=Path("runs/eval"))

    noise_parser = commands.add_parser("noise", help="render an unchanged page N times and count false positives")
    noise_parser.add_argument("page")
    noise_parser.add_argument("--runs", type=int, default=100)
    noise_parser.add_argument("--viewport", choices=list(VIEWPORTS), default="desktop")
    noise_parser.add_argument("--out", type=Path, default=Path("runs/noise"))

    args = parser.parse_args(argv)

    # Imports are inside the branches so `--help` works without loading Playwright.
    if args.command == "diff":
        from ui_sentinel.pipeline import run_diff
        from ui_sentinel.report import write_report

        report = run_diff(args.base, args.head, args.out, args.viewports,
                          RenderOptions(noise_controls=not args.no_noise_controls))
        json_path, markdown_path = write_report(report, args.out)
        flagged = sum(
            1 for viewport in report.viewports for finding in viewport.findings_for("layered")
            if finding.severity != "info"
        )
        print(f"{flagged} flagged finding(s) in {report.seconds:.1f}s")
        print(f"report: {markdown_path}")
        print(f"json:   {json_path}")
        return 0

    if args.command == "check":
        from ui_sentinel.check import run_check, write_check_report
        from ui_sentinel.checklist import Checklist

        intent = args.intent if args.intent is not None else args.intent_file.read_text(encoding="utf-8")
        checklist = None
        if args.checklist is not None:
            checklist = Checklist.model_validate_json(args.checklist.read_text(encoding="utf-8"))
        run = run_check(args.base, args.head, intent, args.out, cache_dir=args.cache_dir,
                        checklist=checklist, viewport_names=args.viewports)
        json_path, markdown_path = write_check_report(run, args.out)
        print(f"{run.count('regression')} regression(s), {run.count('incomplete')} incomplete, "
              f"{run.count('intended')} intended; {run.llm_calls} LLM call(s); {run.seconds:.1f}s")
        print(f"verdict: {markdown_path}")
        # Non-zero exit when the PR has problems, so CI can fail the check.
        return 1 if run.count("regression") or run.count("incomplete") else 0

    if args.command in ("init-db", "serve", "worker"):
        import logging

        import procrastinate
        import psycopg

        # Services run unattended: without this, a worker prints nothing at all
        # (not even "Starting job ..."), and an incident has no timeline to read.
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

        from ui_sentinel.service import db
        from ui_sentinel.service.settings import build_reporter, load_settings
        from ui_sentinel.service.worker import Services, create_app, default_runner, run_worker

        settings = load_settings()
        services = Services(database_url=settings.database_url,
                            runner=default_runner(settings.artifacts_dir, settings.cache_dir),
                            reporter=build_reporter(settings))
        queue = create_app(procrastinate.PsycopgConnector(conninfo=settings.database_url), services)

        if args.command == "init-db":
            with psycopg.connect(settings.database_url, autocommit=True) as conn:
                db.apply_schema(conn)
            with queue.open():
                queue.schema_manager.apply_schema()
            print("database ready")
            return 0
        if args.command == "serve":
            import uvicorn

            from ui_sentinel.service.api import create_api

            uvicorn.run(create_api(settings.database_url, queue, settings.api_token), host=args.host, port=args.port)
            return 0
        run_worker(queue, concurrency=args.concurrency)
        return 0

    if args.command == "eval":
        from ui_sentinel.benchmark import load_samples
        from ui_sentinel.evaluation import run_evaluation

        samples = load_samples(args.samples)
        if not samples:
            print(f"no samples found under {args.samples}", file=sys.stderr)
            return 1
        print(f"evaluating {len(samples)} samples")
        summary = run_evaluation(samples, args.out)
        for method in ("pixel_only", "structural", "layered"):
            m = summary[method]
            print(f"{method:>11}: recall {m['hits']}/{m['expected']}, "
                  f"false-positive findings {m['false_positive_findings']}, "
                  f"clean PRs flagged {m['clean_prs_flagged']}/{m['clean_prs']}")
        print(f"results: {args.out / 'results.md'}")
        return 0

    if args.command == "noise":
        from ui_sentinel.noise_experiment import run_noise_experiment

        run_noise_experiment(args.page, args.runs, args.viewport, args.out)
        print(f"results: {args.out / 'noise-results.json'}")
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
