"""Layer 1 (structure) and layer 3 (geometry): compare two renders' snapshots.

Structure layer: element-by-element comparison of text, attributes,
computed styles and boxes, matched by stable key (see models.ElementSnapshot).

Geometry layer: page issues (truncation, overlap, horizontal overflow,
unnamed controls) that exist in head but did NOT exist in base.

Both layers are pure functions over snapshots: no browser needed, so they
are unit-tested directly (tests/test_diff_structure.py).
"""

from __future__ import annotations

from ui_sentinel.models import ElementSnapshot, Finding, PageIssue

# A box edge must move more than this many px to count as moved/resized.
# Why 2: sub-pixel layout can shift boxes by a fraction of a pixel between
# otherwise identical renders; 2px is above that and below any visible change.
BOX_TOLERANCE_PX = 2.0

# When one element has several kinds of change, it gets ONE finding, named
# after the most important kind. Earlier in this list = more important.
CHANGE_PRECEDENCE: tuple[str, ...] = (
    "visibility_changed",
    "text_changed",
    "attribute_changed",
    "style_changed",
    "resized",
    "moved",
)


def _describe_element_changes(base: ElementSnapshot, head: ElementSnapshot) -> tuple[list[str], list[str], frozenset]:
    """Return (change kinds, human-readable details, style-change signature) for one matched element."""
    kinds: list[str] = []
    details: list[str] = []

    # Step 1: visibility.
    if base.visible != head.visible:
        kinds.append("visibility_changed")
        details.append(f"visible: {base.visible} -> {head.visible}")

    # Step 2: the element's own text.
    if base.own_text != head.own_text:
        kinds.append("text_changed")
        details.append(f"text: {base.own_text!r} -> {head.own_text!r}")

    # Step 3: accessibility/interaction attributes (union of keys, so additions and removals both count).
    changed_attributes = [
        name
        for name in sorted(set(base.attributes) | set(head.attributes))
        if base.attributes.get(name) != head.attributes.get(name)
    ]
    if changed_attributes:
        kinds.append("attribute_changed")
        for name in changed_attributes:
            details.append(f"@{name}: {base.attributes.get(name)!r} -> {head.attributes.get(name)!r}")

    # Step 4: computed styles. The signature (property, old, new) is kept so
    #   inherited copies of the same change on child elements can be dropped later.
    style_changes = frozenset(
        (name, base.styles.get(name), head.styles.get(name))
        for name in sorted(set(base.styles) | set(head.styles))
        if base.styles.get(name) != head.styles.get(name)
    )
    if style_changes:
        kinds.append("style_changed")
        for name, old, new in sorted(style_changes):
            details.append(f"{name}: {old} -> {new}")

    # Step 5: geometry. Size change is a stronger signal than a pure move.
    size_changed = (
        abs(base.box.w - head.box.w) > BOX_TOLERANCE_PX or abs(base.box.h - head.box.h) > BOX_TOLERANCE_PX
    )
    position_changed = (
        abs(base.box.x - head.box.x) > BOX_TOLERANCE_PX or abs(base.box.y - head.box.y) > BOX_TOLERANCE_PX
    )
    if size_changed:
        kinds.append("resized")
        details.append(f"size: {base.box.w:.0f}x{base.box.h:.0f} -> {head.box.w:.0f}x{head.box.h:.0f}")
    elif position_changed:
        kinds.append("moved")
        details.append(f"position: ({base.box.x:.0f},{base.box.y:.0f}) -> ({head.box.x:.0f},{head.box.y:.0f})")

    return kinds, details, style_changes


def diff_elements(
    base_elements: list[ElementSnapshot],
    head_elements: list[ElementSnapshot],
    viewport_name: str,
) -> list[Finding]:
    """Structure layer: one finding per added, removed or changed element."""
    base_by_key = {element.key: element for element in base_elements}
    head_by_key = {element.key: element for element in head_elements}
    findings: list[Finding] = []
    # Remember each finding's style signature so inherited echoes can be removed in step 4.
    style_signature_by_finding: dict[int, frozenset] = {}
    pure_style_findings: set[int] = set()
    resized_only_findings: set[int] = set()

    # Step 1: elements only in base (removed). Invisible ones are ignored: removing
    #   something nobody could see is not a visible change.
    for key, base in base_by_key.items():
        if key not in head_by_key and base.visible:
            findings.append(
                Finding(layer="structure", kind="element_removed", severity="warning",
                        viewport_name=viewport_name, box=base.box, keys=(key,),
                        detail=f"<{base.tag}> {base.own_text!r}".strip())
            )

    # Step 2: elements only in head (added).
    for key, head in head_by_key.items():
        if key not in base_by_key and head.visible:
            findings.append(
                Finding(layer="structure", kind="element_added", severity="warning",
                        viewport_name=viewport_name, box=head.box, keys=(key,),
                        detail=f"<{head.tag}> {head.own_text!r}".strip())
            )

    # Step 3: elements in both.
    for key, head in head_by_key.items():
        base = base_by_key.get(key)
        if base is None:
            continue
        # Invisible in both renders: whatever changed, no one can see it.
        if not base.visible and not head.visible:
            continue
        kinds, details, style_signature = _describe_element_changes(base, head)
        if not kinds:
            continue
        main_kind = min(kinds, key=CHANGE_PRECEDENCE.index)
        # A pure move (nothing changed except position) is "info", not a problem by itself:
        # when something above grows, everything below moves. If the move causes
        # real damage (overlap, truncation, overflow), the geometry layer reports that.
        # Decision recorded in docs/adr/0002-separate-consequences-from-changes.md.
        severity = "info" if kinds == ["moved"] else "warning"
        findings.append(
            Finding(layer="structure", kind=main_kind, severity=severity,
                    viewport_name=viewport_name, box=head.box if head.visible else base.box,
                    keys=(key,), detail="; ".join(details), base_box=base.box)
        )
        style_signature_by_finding[len(findings) - 1] = style_signature
        # "Pure style" = only styles changed (box unchanged). Only these are candidates for echo removal.
        if set(kinds) == {"style_changed"}:
            pure_style_findings.add(len(findings) - 1)
        if kinds == ["resized"]:
            resized_only_findings.add(len(findings) - 1)

    # Step 4: containers that only grew/shrank because of their children.
    #   When a banner is added, <body> gets taller; when a link is added, the
    #   <nav> gets wider. A "resized only" element whose box contains another
    #   finding is reported as info: the child finding is the real change,
    #   and any damage the growth causes (overflow, overlap, truncation) is
    #   reported by the geometry layer. See docs/adr/0002.
    #   (Step 4b below handles the other direction: neighbors stretched by a sibling.)
    for index in resized_only_findings:
        container = findings[index]
        holds_another_finding = any(
            other_index != index and container.box.expanded(1).contains(other.box)
            for other_index, other in enumerate(findings)
        )
        if holds_another_finding:
            container.severity = "info"
            container.detail += " (container of other changes)"

    # Step 4b: neighbors that were only stretched or squeezed by a sibling's change.
    #   In a flex/grid row, cells share a height (and a line shares its width):
    #   when the Free plan's card grows, the Pro and Enterprise cards are
    #   stretched to match; when a button gets narrower, the input next to it
    #   gets wider. Such an element changed nothing itself. It is info when its
    #   PARENT also holds a real change (not inside the element itself).
    #   "Real" = a warning that is not itself resized-only, so two stretched
    #   siblings can never justify each other. Found on real pages (Bootstrap
    #   examples); see docs/adr/0002.
    #   Accepted cost: a leaf squeezed by a sibling without visible damage (no
    #   truncation/overflow/overlap, e.g. an image squashed narrower) is info too.
    real_change_boxes = [
        finding.box for index, finding in enumerate(findings)
        if index not in resized_only_findings and finding.severity != "info"
    ]
    for index in resized_only_findings:
        neighbor = findings[index]
        if neighbor.severity == "info":
            continue
        element = head_by_key.get(neighbor.keys[0]) or base_by_key.get(neighbor.keys[0])
        parent = head_by_key.get(element.parent_key) if element and element.parent_key else None
        if parent is None:
            continue
        own_area = neighbor.box.expanded(1)
        sibling_changed = any(
            parent.box.expanded(1).contains(box) and not own_area.contains(box) for box in real_change_boxes
        )
        if sibling_changed:
            neighbor.severity = "info"
            neighbor.detail += " (stretched or squeezed by a sibling's change)"

    # Step 5: drop inherited echoes. CSS `color`, `font-*` etc. are inherited,
    #   so changing a button's color also changes the computed color of the
    #   <span> inside it. Reporting both is the same change twice. A child
    #   finding is dropped when it only changed styles, its style changes are
    #   a subset of an enclosing element's style changes, and it sits inside
    #   that element's box.
    #
    #   Only an EARLIER finding (document order: ancestors come before their
    #   descendants) that is not itself dropped can absorb a later one. Without
    #   this, an <a> and its only <span>, with the same box and the same color
    #   change, each counted as the other's echo and BOTH were dropped, so the
    #   change vanished from the report (found by a test written after mutation testing).
    echo_indexes: set[int] = set()
    for child_index in sorted(pure_style_findings):
        child = findings[child_index]
        child_signature = style_signature_by_finding[child_index]
        for parent_index, parent_signature in style_signature_by_finding.items():
            if parent_index >= child_index or parent_index in echo_indexes or not parent_signature:
                continue
            parent = findings[parent_index]
            if child_signature <= parent_signature and parent.box.expanded(1).contains(child.box):
                echo_indexes.add(child_index)
                break

    return [finding for index, finding in enumerate(findings) if index not in echo_indexes]


def diff_issues(base_issues: list[PageIssue], head_issues: list[PageIssue], viewport_name: str) -> list[Finding]:
    """Geometry layer: issues present in head but not in base.

    Pre-existing issues on base are not the PR's fault, so they are not reported.
    """
    base_identities = {issue.identity for issue in base_issues}
    findings: list[Finding] = []
    seen_in_head: set = set()
    for issue in head_issues:
        # Skip duplicates within head (the same issue listed twice by the collector).
        if issue.identity in base_identities or issue.identity in seen_in_head:
            continue
        seen_in_head.add(issue.identity)
        findings.append(
            Finding(layer="geometry", kind=issue.kind, severity="error", viewport_name=viewport_name,
                    box=issue.box, keys=issue.keys, detail=issue.detail, related_keys=issue.related_keys)
        )
    return findings
