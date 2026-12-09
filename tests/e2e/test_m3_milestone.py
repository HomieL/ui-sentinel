"""End-to-end test for M3: intent checklist + deterministic replay + incomplete detection.

Uses hand-written checklists (tests/fixtures/checklists, see its README) and a
fake LLM client, so it runs without credentials. The one test that calls the
real API is skipped unless UI_SENTINEL_LIVE_LLM=1.
"""

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from ui_sentinel.benchmark import build_head, load_sample
from ui_sentinel.check import run_check, verdicts_to_json
from ui_sentinel.checklist import Checklist
from ui_sentinel.cli import main

pytestmark = [pytest.mark.e2e, pytest.mark.browser]

REPO = Path(__file__).resolve().parents[2]
SAMPLES = REPO / "benchmark" / "samples"
FIXTURES = REPO / "tests" / "fixtures" / "checklists"


def sample(name):
    loaded = load_sample(SAMPLES / name)
    build_head(loaded)
    return loaded


def cli_check(tmp_path, sample_name, checklist_file):
    s = sample(sample_name)
    exit_code = main(["check", str(s.base_path), str(s.head_path), "--intent", s.intent,
                      "--checklist", str(FIXTURES / checklist_file), "--out", str(tmp_path)])
    verdicts = json.loads((tmp_path / "verdicts.json").read_text(encoding="utf-8"))["verdicts"]
    return exit_code, verdicts


def with_label(verdicts, label):
    return [(v["viewport"], v["summary"]) for v in verdicts if v["label"] == label]


def test_001_requested_change_is_intended_and_mobile_truncation_is_a_regression(tmp_path):
    exit_code, verdicts = cli_check(tmp_path, "001-buy-blue-price-truncated", "buy-button-blue.json")
    assert exit_code == 1
    regressions = with_label(verdicts, "regression")
    assert any(vp == "mobile" and "text_truncated testid=price" in s for vp, s in regressions)
    assert not any(vp != "mobile" for vp, _ in regressions)
    intended_viewports = {vp for vp, s in with_label(verdicts, "intended") if "testid=buy-button" in s}
    assert intended_viewports == {"desktop", "tablet", "mobile"}
    assert with_label(verdicts, "incomplete") == []
    assert (tmp_path / "verdict.md").exists() and (tmp_path / "report.md").exists()


def test_005_lost_accessible_name_is_a_regression_even_on_the_intended_element(tmp_path):
    exit_code, verdicts = cli_check(tmp_path, "005-wishlist-icon-loses-name", "wishlist-icon.json")
    assert exit_code == 1
    a11y = {vp for vp, s in with_label(verdicts, "regression") if "axe:button-name" in s}
    assert a11y == {"desktop", "tablet", "mobile"}
    assert with_label(verdicts, "incomplete") == []
    assert "Not checkable from the intent" in (tmp_path / "verdict.md").read_text(encoding="utf-8")


def test_008_change_made_only_on_desktop_is_incomplete_on_tablet_and_mobile(tmp_path):
    exit_code, verdicts = cli_check(tmp_path, "008-incomplete-buy-blue-desktop-only", "buy-button-blue.json")
    assert exit_code == 1
    assert {vp for vp, _ in with_label(verdicts, "incomplete")} == {"tablet", "mobile"}
    assert with_label(verdicts, "regression") == []


def test_002_clean_pr_passes(tmp_path):
    exit_code, verdicts = cli_check(tmp_path, "002-clean-buy-blue", "buy-button-blue.json")
    assert exit_code == 0
    assert with_label(verdicts, "regression") == [] and with_label(verdicts, "incomplete") == []


class FakeClient:
    """Returns the fixture checklist as if the LLM had written it; counts calls."""

    def __init__(self, checklist):
        self.calls = 0
        self._checklist = checklist
        self.beta = SimpleNamespace(messages=SimpleNamespace(parse=self._parse))

    def _parse(self, **request):
        self.calls += 1
        return SimpleNamespace(stop_reason="end_turn", stop_details=None, model="claude-opus-5-5",
                               parsed_output=self._checklist.model_copy(deep=True),
                               usage=SimpleNamespace(input_tokens=1500, output_tokens=150))


def test_replay_makes_zero_llm_calls_and_gives_identical_verdicts(tmp_path):
    s = sample("001-buy-blue-price-truncated")
    client = FakeClient(Checklist.model_validate_json((FIXTURES / "buy-button-blue.json").read_text(encoding="utf-8")))
    cache = tmp_path / "cache"
    first = run_check(str(s.base_path), str(s.head_path), s.intent, tmp_path / "run1", cache_dir=cache, client=client)
    second = run_check(str(s.base_path), str(s.head_path), s.intent, tmp_path / "run2", cache_dir=cache, client=client)
    assert (first.llm_calls, second.llm_calls, client.calls) == (1, 0, 1)
    assert verdicts_to_json(first) == verdicts_to_json(second)


@pytest.mark.skipif(os.environ.get("UI_SENTINEL_LIVE_LLM") != "1",
                    reason="calls the real Claude API (costs money); set UI_SENTINEL_LIVE_LLM=1 to run")
def test_live_compiled_intent_detects_the_incomplete_change(tmp_path):
    s = sample("008-incomplete-buy-blue-desktop-only")
    run = run_check(str(s.base_path), str(s.head_path), s.intent, tmp_path, cache_dir=tmp_path / "cache")
    assert run.llm_calls == 1
    assert {v.viewport_name for v in run.verdicts if v.label == "incomplete"} == {"tablet", "mobile"}
