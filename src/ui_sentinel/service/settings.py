"""Service configuration, from environment variables only (12-factor; nothing secret in files or code).

  UI_SENTINEL_DATABASE_URL           postgresql://... (required)
  UI_SENTINEL_API_TOKEN              if set, required as a Bearer token on the API
  UI_SENTINEL_ARTIFACTS_DIR          where screenshots/reports go (default: runs/service)
  UI_SENTINEL_CACHE_DIR              compiled-checklist cache (default: .ui-sentinel-cache/checklists)
  UI_SENTINEL_GITHUB_APP_ID          } both set -> report results as GitHub check runs
  UI_SENTINEL_GITHUB_PRIVATE_KEY_FILE}   (PEM file of the GitHub App's private key)
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    database_url: str
    api_token: str | None
    artifacts_dir: Path
    cache_dir: Path
    github_app_id: str | None
    github_private_key_file: Path | None


def load_settings(environ: dict[str, str] | None = None) -> Settings:
    env = os.environ if environ is None else environ
    database_url = env.get("UI_SENTINEL_DATABASE_URL")
    if not database_url:
        raise RuntimeError("UI_SENTINEL_DATABASE_URL is not set")
    key_file = env.get("UI_SENTINEL_GITHUB_PRIVATE_KEY_FILE")
    return Settings(
        database_url=database_url,
        api_token=env.get("UI_SENTINEL_API_TOKEN") or None,
        artifacts_dir=Path(env.get("UI_SENTINEL_ARTIFACTS_DIR", "runs/service")),
        cache_dir=Path(env.get("UI_SENTINEL_CACHE_DIR", ".ui-sentinel-cache/checklists")),
        github_app_id=env.get("UI_SENTINEL_GITHUB_APP_ID") or None,
        github_private_key_file=Path(key_file) if key_file else None,
    )


def build_reporter(settings: Settings):
    """GitHub check-run reporter if an App is configured, else a no-op reporter."""
    from ui_sentinel.service.reporter import GitHubCheckRunReporter, NullReporter

    if not (settings.github_app_id and settings.github_private_key_file):
        return NullReporter()
    from githubkit import AppAuthStrategy, GitHub

    app_client = GitHub(AppAuthStrategy(settings.github_app_id,
                                        settings.github_private_key_file.read_text(encoding="utf-8")))

    def client_for_repo(owner: str, repo: str):
        # Find the App's installation on this repo, then act as that installation.
        installation = app_client.rest.apps.get_repo_installation(owner, repo).parsed_data
        return app_client.with_auth(app_client.auth.as_installation(installation.id))

    return GitHubCheckRunReporter(client_for_repo)
