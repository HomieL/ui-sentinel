from pathlib import Path

import pytest

from ui_sentinel.service.reporter import NullReporter
from ui_sentinel.service.settings import build_reporter, load_settings


def test_database_url_is_required():
    with pytest.raises(RuntimeError, match="UI_SENTINEL_DATABASE_URL"):
        load_settings({})


def test_defaults_and_overrides():
    settings = load_settings({"UI_SENTINEL_DATABASE_URL": "postgresql://x/y"})
    assert settings.api_token is None and settings.github_app_id is None
    assert settings.artifacts_dir == Path("runs/service")
    custom = load_settings({"UI_SENTINEL_DATABASE_URL": "postgresql://x/y", "UI_SENTINEL_API_TOKEN": "t",
                            "UI_SENTINEL_ARTIFACTS_DIR": "/data/runs"})
    assert custom.api_token == "t" and custom.artifacts_dir == Path("/data/runs")


def test_empty_token_means_no_token():
    assert load_settings({"UI_SENTINEL_DATABASE_URL": "x", "UI_SENTINEL_API_TOKEN": ""}).api_token is None


def test_without_a_github_app_reporting_is_a_no_op():
    assert isinstance(build_reporter(load_settings({"UI_SENTINEL_DATABASE_URL": "x"})), NullReporter)
    # Only one of the two GitHub settings is not enough either.
    half = load_settings({"UI_SENTINEL_DATABASE_URL": "x", "UI_SENTINEL_GITHUB_APP_ID": "123"})
    assert isinstance(build_reporter(half), NullReporter)
