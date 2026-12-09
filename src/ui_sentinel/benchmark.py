"""Load benchmark samples and build their head pages.

A sample is a directory with a sample.json:

  {
    "id": "001-...",
    "base": "../../pages/product.html",     # path relative to the sample dir
    "intent": "PR description text",
    "edits": [{"old": "...", "new": "..."}],# the PR, as exact text replacements on base
    "labels": {
      "intended_elements": ["testid=buy-button"],
      "regressions": [{"kind": "...", "element": "testid=price", "viewports": ["mobile"], "note": "..."}],
      "incomplete":  [{"element": "...", "viewports": [...], "note": "..."}]
    },
    "notes": "how the bug was injected"
  }

Why edits instead of a hand-written head.html: the PR is then explicit and
reviewable in one place, and head.html can always be rebuilt from base.
`build_head` writes head.html next to sample.json.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class LabeledRegression:
    kind: str
    element: str
    viewports: list[str]
    note: str = ""


@dataclass
class LabeledIncomplete:
    element: str
    viewports: list[str]
    note: str = ""


@dataclass
class Sample:
    sample_id: str
    directory: Path
    base_path: Path
    head_path: Path
    intent: str
    edits: list[dict]
    intended_elements: list[str]
    regressions: list[LabeledRegression] = field(default_factory=list)
    incomplete: list[LabeledIncomplete] = field(default_factory=list)

    @property
    def is_clean(self) -> bool:
        """A clean PR has no unrequested breakage (it may still be incomplete)."""
        return not self.regressions


def load_sample(directory: Path) -> Sample:
    raw = json.loads((directory / "sample.json").read_text(encoding="utf-8"))
    labels = raw["labels"]
    return Sample(
        sample_id=raw["id"],
        directory=directory,
        base_path=(directory / raw["base"]).resolve(),
        head_path=directory / "head.html",
        intent=raw["intent"],
        edits=raw["edits"],
        intended_elements=list(labels.get("intended_elements", [])),
        regressions=[LabeledRegression(**item) for item in labels.get("regressions", [])],
        incomplete=[LabeledIncomplete(**item) for item in labels.get("incomplete", [])],
    )


def load_samples(samples_root: Path) -> list[Sample]:
    """All samples under `samples_root`, sorted by id so runs are in a stable order."""
    directories = sorted(path.parent for path in samples_root.glob("*/sample.json"))
    return [load_sample(directory) for directory in directories]


def apply_edits(base_html: str, edits: list[dict]) -> str:
    """Apply each edit in order. Each `old` text must occur exactly once.

    Exactly once, because a replacement that silently matched twice (or zero
    times) would produce a different PR than the one the labels describe.
    """
    html = base_html
    for index, edit in enumerate(edits):
        occurrences = html.count(edit["old"])
        if occurrences != 1:
            raise ValueError(f"edit #{index} 'old' text occurs {occurrences} times (must be exactly 1): {edit['old'][:80]!r}")
        html = html.replace(edit["old"], edit["new"])
    return html


def build_head(sample: Sample) -> Path:
    base_html = sample.base_path.read_text(encoding="utf-8")
    sample.head_path.write_text(apply_edits(base_html, sample.edits), encoding="utf-8")
    return sample.head_path
