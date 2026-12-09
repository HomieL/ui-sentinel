"""The one rule for "is this finding on that element?", shared by evaluation.py and classify.py.

Keeping it in one place means the benchmark scores findings with exactly the
rule the product uses to label them.
"""

from __future__ import annotations

from ui_sentinel.models import Box, Finding

# A finding is "on" an element when at least this share of the finding's area lies inside the element's box.
MATCH_SHARE = 0.5


def finding_is_on(finding: Finding, key: str | None, box: Box | None) -> bool:
    """True if the finding names the element's key, or at least MATCH_SHARE of its area lies in `box`."""
    if key is not None and key in finding.keys:
        return True
    if box is None or finding.box.area == 0:
        return False
    return finding.box.intersection_area(box) / finding.box.area >= MATCH_SHARE
