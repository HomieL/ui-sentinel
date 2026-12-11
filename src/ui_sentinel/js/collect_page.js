// collect_page.js
//
// Runs INSIDE the browser page (via Playwright page.evaluate) after the page
// has settled. It returns plain JSON, so all real decisions (diffing,
// classification) happen in Python where they are easy to test.
//
// Returns:
//   {
//     elements:   [{key, tag, ownText, box, visible, styles, attributes, isTruncated}],
//     issues:     [{kind, keys, box, detail}],
//     pageWidth, pageHeight
//   }
//
// The argument is { styleProperties, axeViolations }:
//   styleProperties: computed-style properties to record (the list lives in Python).
//   axeViolations:   [{ruleId, impact, help, selector}] from axe-core, which ran
//                    just before this script; each selector is resolved here to
//                    our element key and box so Python can diff base vs head.

({ styleProperties, axeViolations }) => {
  // Step 0: constants.
  // Tags that never render visible content; skipping them keeps the element list small.
  const SKIP_TAGS = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "META", "LINK", "HEAD", "TITLE", "BR"]);
  // Attributes that change accessibility or interaction even when pixels do not.
  const RECORDED_ATTRIBUTES = [
    "role", "aria-label", "aria-labelledby", "aria-hidden", "alt", "title",
    "disabled", "tabindex", "href", "type",
  ];
  // Tags that are "content" by themselves even without their own text (used by the overlap check).
  const CONTENT_TAGS = new Set(["IMG", "BUTTON", "INPUT", "SELECT", "TEXTAREA", "A", "SVG", "VIDEO", "CANVAS"]);
  // An overlap smaller than this (in px, on each axis) is treated as touching, not overlapping.
  // Why: borders and sub-pixel rounding make adjacent boxes overlap by ~1px all the time.
  const OVERLAP_MIN_PX = 2;
  // Same idea for truncation: scrollWidth can exceed clientWidth by 1px from rounding alone.
  const TRUNCATION_SLACK_PX = 1;

  const viewportWidth = window.innerWidth;
  const scrollX = window.scrollX;
  const scrollY = window.scrollY;

  // Step 1: build a stable key for each element so base and head can be matched.
  //   Prefer data-testid, then id. Otherwise build a short DOM path, anchored
  //   at the nearest ancestor that has a testid or id, because a path anchored
  //   there survives unrelated edits elsewhere in the page.
  function stableKey(element) {
    const testId = element.getAttribute("data-testid");
    if (testId) return "testid=" + testId;
    if (element.id) return "#" + element.id;

    const parts = [];
    let node = element;
    while (node && node.nodeType === Node.ELEMENT_NODE && node !== document.documentElement) {
      const ancestorTestId = node.getAttribute("data-testid");
      if (node !== element && ancestorTestId) { parts.unshift("testid=" + ancestorTestId); break; }
      if (node !== element && node.id) { parts.unshift("#" + node.id); break; }
      // nth-of-type counts only same-tag siblings, so adding a <div> does not shift <p> paths.
      let index = 1;
      let sibling = node.previousElementSibling;
      while (sibling) {
        if (sibling.tagName === node.tagName) index += 1;
        sibling = sibling.previousElementSibling;
      }
      parts.unshift(node.tagName.toLowerCase() + ":nth-of-type(" + index + ")");
      node = node.parentElement;
    }
    return parts.join(">");
  }

  // Step 2: text that belongs to this element itself (direct text nodes only).
  //   Why not innerText: a parent's innerText repeats all its children's
  //   text, so one changed word would show up on every ancestor.
  function ownText(element) {
    let text = "";
    for (const child of element.childNodes) {
      if (child.nodeType === Node.TEXT_NODE) text += " " + child.textContent;
    }
    return text.replace(/\s+/g, " ").trim().slice(0, 200);
  }

  // Step 3: document-space box (viewport rect + current scroll offset).
  function documentBox(rect) {
    return { x: rect.left + scrollX, y: rect.top + scrollY, w: rect.width, h: rect.height };
  }

  // Step 3b: the box around the element's OWN text glyphs, or null if it has none.
  //   Why: a block element such as <h1> has a box as wide as its container even
  //   when its text is short. Using that box for overlap/occlusion checks would
  //   report a badge in the empty right half of the line as "overlapping".
  function ownTextBox(element) {
    let left = Infinity, top = Infinity, right = -Infinity, bottom = -Infinity;
    for (const child of element.childNodes) {
      if (child.nodeType !== Node.TEXT_NODE || child.textContent.trim() === "") continue;
      const range = document.createRange();
      range.selectNodeContents(child);
      for (const rect of range.getClientRects()) {
        if (rect.width === 0 || rect.height === 0) continue;
        left = Math.min(left, rect.left);
        top = Math.min(top, rect.top);
        right = Math.max(right, rect.right);
        bottom = Math.max(bottom, rect.bottom);
      }
    }
    if (left === Infinity) return null;

    // Clip to every self-or-ancestor box that hides overflow. Why: a Range
    //   reports the full text width even when overflow:hidden cuts the text
    //   off, so "$1,299.99" truncated to "$…" would still look 125px wide and
    //   falsely "overlap" the button next to it.
    for (let node = element; node && node !== document.documentElement; node = node.parentElement) {
      const style = window.getComputedStyle(node);
      const clips = (value) => value !== "visible";
      if (!clips(style.overflowX) && !clips(style.overflowY)) continue;
      const clipRect = node.getBoundingClientRect();
      if (clips(style.overflowX)) { left = Math.max(left, clipRect.left); right = Math.min(right, clipRect.right); }
      if (clips(style.overflowY)) { top = Math.max(top, clipRect.top); bottom = Math.min(bottom, clipRect.bottom); }
    }
    if (right <= left || bottom <= top) return null;  // fully clipped away: nothing visible to overlap
    return { x: left + scrollX, y: top + scrollY, w: right - left, h: bottom - top };
  }

  function isVisible(element, style, rect) {
    return (
      style.display !== "none" &&
      style.visibility !== "hidden" &&
      parseFloat(style.opacity) > 0 &&
      rect.width > 0 &&
      rect.height > 0
    );
  }

  // Step 4: is this element's content cut off by its own overflow clipping?
  //   Only counts when overflow is hidden/clip: with overflow:visible the
  //   content spills out instead (that case is caught by the overlap check).
  function isTruncated(element, style) {
    if (!element.textContent || element.textContent.trim() === "") return false;
    const clipsX = style.overflowX === "hidden" || style.overflowX === "clip";
    const clipsY = style.overflowY === "hidden" || style.overflowY === "clip";
    const overflowsX = element.scrollWidth > element.clientWidth + TRUNCATION_SLACK_PX;
    const overflowsY = element.scrollHeight > element.clientHeight + TRUNCATION_SLACK_PX;
    return (clipsX && overflowsX) || (clipsY && overflowsY);
  }

  // Step 5 (removed): accessibility rules are NOT hand-written here. axe-core
  //   (Deque's reference implementation) runs before this script; step 7e only
  //   maps its results onto our element keys.

  // Step 6: walk every element once and record what we need.
  const elements = [];
  const keyCounts = new Map();          // to make duplicate keys unique (e.g. repeated testids in a list)
  const keyByElement = new Map();       // element -> its final key (used to map axe results in step 7e)
  const visibleRecords = [];            // {element, key, box, rect} for the checks below

  for (const element of document.body.querySelectorAll("*")) {
    if (SKIP_TAGS.has(element.tagName.toUpperCase())) continue;
    // Skip elements inside an <svg>: their internal shapes are drawing details, not page structure.
    if (element.closest("svg") && element.tagName.toUpperCase() !== "SVG") continue;

    let key = stableKey(element);
    const seen = keyCounts.get(key) || 0;
    keyCounts.set(key, seen + 1);
    if (seen > 0) key = key + "[" + (seen + 1) + "]";
    keyByElement.set(element, key);

    const style = window.getComputedStyle(element);
    const rect = element.getBoundingClientRect();
    const visible = isVisible(element, style, rect);

    const styles = {};
    for (const property of styleProperties) styles[property] = style.getPropertyValue(property);

    const attributes = {};
    for (const name of RECORDED_ATTRIBUTES) {
      if (element.hasAttribute(name)) attributes[name] = element.getAttribute(name);
    }

    const box = documentBox(rect);
    const truncated = visible && isTruncated(element, style);
    elements.push({
      key, tag: element.tagName.toLowerCase(), ownText: ownText(element),
      box, visible, styles, attributes, isTruncated: truncated,
      // Document order visits a parent before its children, so its key is known here.
      // null for children of <body> (body itself is not collected). Used to tell a
      // neighbor that was only stretched by a sibling's change (diff_structure step 4).
      parentKey: keyByElement.get(element.parentElement) || null,
    });
    if (visible) visibleRecords.push({ element, key, box, rect });
  }

  // Step 7: page-level checks. Each produces "issues" for THIS render; Python
  //   later keeps only issues that are new in head compared with base.
  const issues = [];

  // 7a. Truncated text.
  for (const record of elements) {
    if (record.isTruncated) {
      issues.push({ kind: "text_truncated", keys: [record.key], box: record.box, detail: "content clipped by overflow" });
    }
  }

  // 7b. Horizontal overflow: the page is wider than the viewport, so mobile
  //     users must scroll sideways. A classic broken-breakpoint symptom.
  //     We report the deepest elements that stick out past the right edge.
  const pageWidth = document.documentElement.scrollWidth;
  if (pageWidth > viewportWidth + TRUNCATION_SLACK_PX) {
    const sticksOut = visibleRecords.filter((r) => r.rect.right > viewportWidth + TRUNCATION_SLACK_PX);
    // "Deepest" = no other offender inside it; avoids blaming <body> and <main> for one wide child.
    const deepest = sticksOut.filter((r) => !sticksOut.some((other) => other !== r && r.element.contains(other.element)));
    const offenders = deepest.slice(0, 10);
    if (offenders.length > 0) {
      const minX = Math.min(...offenders.map((r) => r.box.x));
      const minY = Math.min(...offenders.map((r) => r.box.y));
      const maxX = Math.max(...offenders.map((r) => r.box.x + r.box.w));
      const maxY = Math.max(...offenders.map((r) => r.box.y + r.box.h));
      issues.push({
        kind: "horizontal_overflow",
        // Page-level issue: its identity is the page, not the offenders, so
        // a base that already overflowed is not re-reported because a
        // different element now sticks out.
        keys: ["page"],
        // Who sticks out. Not part of the identity (keys) above, but it is what a
        // reviewer must fix, and evaluation matches the finding to the element that
        // overflows through these: overflowing content lies OUTSIDE its container's
        // box by definition, so box overlap can never connect the two.
        relatedKeys: offenders.map((r) => r.key),
        box: { x: minX, y: minY, w: maxX - minX, h: maxY - minY },
        detail: "page is " + pageWidth + "px wide in a " + viewportWidth + "px viewport; sticking out: " +
          offenders.map((r) => r.key).join(", "),
      });
    }
  }

  // 7c. Overlapping content. Only "content" elements are compared (they have
  //     their own text, are images/controls, or role=img), and never an
  //     element with its own ancestor, because a parent always overlaps its child.
  //     Controls and images use their element box (their background is visible);
  //     plain text elements use the box around their actual text (see ownTextBox).
  const contentRecords = [];
  for (const r of visibleRecords) {
    const isBoxContent = CONTENT_TAGS.has(r.element.tagName.toUpperCase()) || r.element.getAttribute("role") === "img";
    const textBox = isBoxContent ? null : ownTextBox(r.element);
    if (isBoxContent) contentRecords.push({ ...r, contentBox: r.box });
    else if (textBox) contentRecords.push({ ...r, contentBox: textBox });
  }

  function intersect(a, b) {
    const left = Math.max(a.x, b.x);
    const top = Math.max(a.y, b.y);
    const width = Math.min(a.x + a.w, b.x + b.w) - left;
    const height = Math.min(a.y + a.h, b.y + b.h) - top;
    return { x: left, y: top, w: width, h: height };
  }

  //     Overlapping pairs are collected first and pushed after step 7d,
  //     because an overlap that an occlusion already explains is dropped there.
  const overlapCandidates = [];  // {a, b, overlap}
  for (let i = 0; i < contentRecords.length; i += 1) {
    for (let j = i + 1; j < contentRecords.length; j += 1) {
      const a = contentRecords[i];
      const b = contentRecords[j];
      if (a.element.contains(b.element) || b.element.contains(a.element)) continue;
      const overlap = intersect(a.contentBox, b.contentBox);
      if (overlap.w > OVERLAP_MIN_PX && overlap.h > OVERLAP_MIN_PX) {
        overlapCandidates.push({ a, b, overlap });
      }
    }
  }

  // 7d. Occluded content: something else is painted on top of a content
  //     element (e.g. a fixed header covering a title). The overlap check
  //     cannot see this when the cover is a plain container, not content.
  //     Method: ask the browser which element is top-most at 5 points of the
  //     content box (center + 4 corners inset by 3px). elementFromPoint only
  //     works inside the viewport, so only content in the first screen is
  //     checked; a known Phase-1 limitation.
  //
  //     The cover is reported as its LAYER: the nearest ancestor-or-self that
  //     is position fixed/absolute/sticky (and does not contain the covered
  //     element). elementFromPoint returns the deepest element, e.g. the logo
  //     text inside a fixed header, but what covers the content is the header.
  //     One layer covering one element = one issue, whichever child was hit.
  const OCCLUSION_INSET_PX = 3;
  const LAYER_POSITIONS = new Set(["fixed", "absolute", "sticky"]);
  const viewportHeight = window.innerHeight;
  const occlusions = [];  // {covered: element, layer: element}, used to drop explained overlaps below

  function coverLayer(topElement, coveredElement) {
    for (let node = topElement; node && node !== document.body; node = node.parentElement) {
      if (node.contains(coveredElement)) break;  // went too far up: this ancestor holds both
      if (LAYER_POSITIONS.has(window.getComputedStyle(node).position)) return node;
    }
    return topElement;  // no positioned layer: the top-most element itself is the cover
  }

  for (const r of contentRecords) {
    const b = r.contentBox;
    const points = [
      [b.x + b.w / 2, b.y + b.h / 2],
      [b.x + OCCLUSION_INSET_PX, b.y + OCCLUSION_INSET_PX],
      [b.x + b.w - OCCLUSION_INSET_PX, b.y + OCCLUSION_INSET_PX],
      [b.x + OCCLUSION_INSET_PX, b.y + b.h - OCCLUSION_INSET_PX],
      [b.x + b.w - OCCLUSION_INSET_PX, b.y + b.h - OCCLUSION_INSET_PX],
    ];
    const coveredBy = new Map();  // covering layer -> number of covered points
    for (const [docX, docY] of points) {
      const viewX = docX - scrollX;
      const viewY = docY - scrollY;
      if (viewX < 0 || viewY < 0 || viewX >= viewportWidth || viewY >= viewportHeight) continue;
      const top = document.elementFromPoint(viewX, viewY);
      // Not covered if the top element is this element, something inside it,
      // or one of its ancestors (e.g. its own padding area).
      if (!top || top === r.element || r.element.contains(top) || top.contains(r.element)) continue;
      const layer = coverLayer(top, r.element);
      coveredBy.set(layer, (coveredBy.get(layer) || 0) + 1);
    }
    for (const [layer, count] of coveredBy) {
      const layerBox = documentBox(layer.getBoundingClientRect());
      const overlap = intersect(b, layerBox);
      occlusions.push({ covered: r.element, layer });
      issues.push({
        kind: "element_occluded",
        keys: [r.key, keyByElement.get(layer) || stableKey(layer)],  // NOT sorted: (covered, cover)
        box: overlap.w > 0 && overlap.h > 0 ? overlap : b,
        detail: count + " of 5 sample points covered",
      });
    }
  }

  // 7c (continued). Report overlaps that no occlusion explains. An overlap of
  //     (a, b) is explained when b is occluded by a layer that contains a (or
  //     vice versa): "the header covers the image" already says it, and
  //     "the logo overlaps the image" would be the same problem reported twice.
  for (const { a, b, overlap } of overlapCandidates) {
    const explained = occlusions.some(({ covered, layer }) =>
      (covered === b.element && layer.contains(a.element)) ||
      (covered === a.element && layer.contains(b.element)));
    if (explained) continue;
    issues.push({
      kind: "elements_overlap",
      keys: [a.key, b.key].sort(),
      box: overlap,
      detail: Math.round(overlap.w) + "x" + Math.round(overlap.h) + "px overlap",
    });
  }

  // 7e. Accessibility violations found by axe-core, mapped to our keys and boxes.
  //     keys = [element key, "axe:<rule id>"], so the same rule on the same
  //     element in base and head is recognized as the same (pre-existing) issue.
  for (const violation of axeViolations || []) {
    let element = null;
    try {
      element = document.querySelector(violation.selector);
    } catch (error) {
      continue;  // axe produced a selector this browser cannot parse; skip rather than crash
    }
    if (!element) continue;
    const key = keyByElement.get(element) || stableKey(element);
    issues.push({
      kind: "a11y_violation",
      keys: [key, "axe:" + violation.ruleId],
      box: documentBox(element.getBoundingClientRect()),
      detail: violation.ruleId + " (" + violation.impact + "): " + violation.help,
    });
  }

  return {
    elements,
    issues,
    pageWidth,
    pageHeight: document.documentElement.scrollHeight,
  };
}
