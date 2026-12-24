"""The load test's helpers: every reported p50/p95 comes from percentile()."""

import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "loadtest" / "run_load.py"


@pytest.fixture(scope="module")
def run_load():
    spec = importlib.util.spec_from_file_location("run_load", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def percentile(run_load):
    return run_load.percentile


def test_matches_postgres_percentile_cont_definition(percentile):
    # percentile_cont: linear interpolation between closest ranks.
    values = [10, 20, 30, 40]
    assert percentile(values, 0.5) == 25          # halfway between 20 and 30
    assert percentile(values, 0.95) == pytest.approx(38.5)   # 30 + 0.85 * 10
    assert percentile(values, 0.0) == 10 and percentile(values, 1.0) == 40


def test_order_of_input_does_not_matter_and_single_value_works(percentile):
    assert percentile([40, 10, 30, 20], 0.5) == 25
    assert percentile([7.0], 0.95) == 7.0


def test_layout_is_processes_by_threads(run_load):
    assert run_load.parse_layout("4x2") == (4, 2)
    assert run_load.parse_layout("1X8") == (1, 8)
