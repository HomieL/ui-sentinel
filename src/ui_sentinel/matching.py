"""The one rule for "is this finding on that element?", shared by evaluation.py and classify.py.

Keeping it in one place means the benchmark scores findings with exactly the
rule the product uses to label them.
"""

from __future__ import annotations

from ui_sentinel.models import Box, Finding

# A finding is "on" an element when at least this share of the finding's area lies inside the element's box.
MATCH_SHARE = 0.5


def is_same_or_inside(candidate: str, key: str) -> bool:
    """True if element key `candidate` is `key` itself or a descendant of it.

    Keys of descendants without their own testid/id are paths anchored at the
    nearest ancestor that has one, or at <body> (see collect_page.js stableKey),
    so a descendant's key starts with its ancestor's key followed by ">".
    """
    return candidate == key or candidate.startswith(key + ">")


def finding_is_on(finding: Finding, key: str | None, box: Box | None) -> bool:
    """True if the finding names the element (or a descendant of it), or MATCH_SHARE of its area lies in `box`.

    Names include related_keys, e.g. the elements that make the page overflow.
    That matters because overflowing content lies OUTSIDE its container's box
    by definition, so the box test alone can never tie the overflow to the
    container (a nav with too many links) that overflows.
    """
    if key is not None and any(is_same_or_inside(name, key) for name in (*finding.keys, *finding.related_keys)):
        return True
    if box is None or finding.box.area == 0:
        return False
    return finding.box.intersection_area(box) / finding.box.area >= MATCH_SHARE
