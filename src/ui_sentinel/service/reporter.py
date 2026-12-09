"""Report a job's state to GitHub as a check run, idempotently (ADR 0004, decision 3).

The first report creates the check run and stores its id on the job row
(db.claim_check_run_id). Every later report updates that same check run, so
retries and re-deliveries never create a second one.

Reporting is best-effort: a GitHub outage must not fail the check itself.
The job row in our database is the source of truth; the next report catches up.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, Protocol

from ui_sentinel.service import db

log = logging.getLogger(__name__)

CHECK_NAME = "UI Sentinel"
# GitHub's limit for output.summary / output.text (characters).
GITHUB_TEXT_LIMIT = 65_535


class Reporter(Protocol):
    def report(self, conn: Any, job: dict, status: str, conclusion: str | None, title: str, summary: str) -> None: ...


class NullReporter:
    """Used when no GitHub App is configured: reporting is a no-op."""

    def report(self, conn, job, status, conclusion, title, summary) -> None:
        return None


def _truncate(text: str) -> str:
    if len(text) <= GITHUB_TEXT_LIMIT:
        return text
    marker = "\n\n…(truncated)"
    return text[: GITHUB_TEXT_LIMIT - len(marker)] + marker


class GitHubCheckRunReporter:
    """Creates/updates one GitHub check run per job.

    `client_for_repo(owner, repo)` returns a githubkit GitHub client
    authenticated as the GitHub App installation for that repo (see
    service/github_app.py). Injected so tests can pass a fake.
    """

    def __init__(self, client_for_repo: Callable[[str, str], Any]):
        self._client_for_repo = client_for_repo

    def report(self, conn, job, status, conclusion, title, summary) -> None:
        owner, repo = job["repo"].split("/", 1)
        data: dict[str, Any] = {
            "name": CHECK_NAME,
            "status": status,  # "queued" | "in_progress" | "completed"
            "output": {"title": title[:255], "summary": _truncate(summary)},
        }
        if conclusion is not None:
            data["conclusion"] = conclusion
        try:
            client = self._client_for_repo(owner, repo)
            existing_id = job.get("github_check_run_id")
            if existing_id is None:
                # Step 1: first report -> create, then keep whichever id was stored first.
                created = client.rest.checks.create(owner, repo, data={
                    **data, "head_sha": job["head_sha"], "external_id": str(job["id"])})
                new_id = created.parsed_data.id
                kept_id = db.claim_check_run_id(conn, job["id"], new_id)
                job["github_check_run_id"] = kept_id
                if kept_id != new_id:
                    # Lost a race with another reporter: update the winner's run instead.
                    client.rest.checks.update(owner, repo, kept_id, data=data)
            else:
                # Step 2: every later report -> update the same check run.
                client.rest.checks.update(owner, repo, existing_id, data=data)
        except Exception:  # noqa: BLE001 - reporting must never fail the job; the DB row is the truth
            log.exception("could not report job %s to GitHub", job["id"])
