#!/usr/bin/env node
// Print the issues that are NEW in head compared with base, using ui-diff's own rule.
//
// Usage: node ui_diff_new_issues.cjs <base.issues.json> <head.issues.json>
// Output: JSON array of head issues that ui-diff would report as new.
//
// issueKeys() and newIssues() below are copied VERBATIM from ui-diff
// (https://github.com/davidamunga/ui-diff, skills/ui-diff/scripts/stylediff.cjs,
// commit fa0f3624d6fba147da99391babdd5b09da030811), because stylediff.cjs does not export them
// and the differential test must use ui-diff's rule, not ours.
//
// ui-diff is MIT licensed:
//   MIT License. Copyright (c) 2026 David Amunga.
//   Permission is hereby granted, free of charge, to any person obtaining a copy of this software
//   and associated documentation files (the "Software"), to deal in the Software without
//   restriction, including without limitation the rights to use, copy, modify, merge, publish,
//   distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the
//   Software is furnished to do so, subject to the following conditions: The above copyright
//   notice and this permission notice shall be included in all copies or substantial portions of
//   the Software. THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND.
const fs = require('fs');

// ---- verbatim from ui-diff stylediff.cjs ----
// Strict key: same element in the same place. Loose key: same element by tag + text/identity
// even if a wrapper was added around it. An issue is pre-existing if base has either.
function issueKeys(i) {
  const s = (e) => `${e.path}|${e.ident}|${e.text}`;
  const l = (e) => (e.text || e.ident ? `${e.tag}|${e.ident}|${e.text}` : null);
  const t = `${i.type}|${i.rule || ''}|`;
  if (i.other) {
    const pair = (f) => (f(i.el) && f(i.other) ? t + [f(i.el), f(i.other)].sort().join('&') : null);
    return [pair(s), pair(l)];
  }
  return [t + s(i.el), l(i.el) && t + l(i.el)];
}

function newIssues(base, head) {
  if (!base) return { list: head.issues, existing: 0 };
  const bag = new Map();
  for (const i of base.issues) for (const k of issueKeys(i)) if (k) bag.set(k, (bag.get(k) || 0) + 1);
  const baseOverflow = base.issues.find((i) => i.type === 'pageOverflow');
  const list = [];
  let existing = 0;
  for (const i of head.issues) {
    // Sideways scroll is one issue per page: pre-existing unless the page got noticeably wider.
    if (i.type === 'pageOverflow' && baseOverflow && i.detail.page <= baseOverflow.detail.page + 8) { existing++; continue; }
    const k = issueKeys(i).find((x) => x && bag.get(x) > 0);
    if (k) { bag.set(k, bag.get(k) - 1); existing++; } else list.push(i);
  }
  return { list, existing };
}
// ---- end verbatim ----

const [basePath, headPath] = process.argv.slice(2);
const base = JSON.parse(fs.readFileSync(basePath, 'utf8'));
const head = JSON.parse(fs.readFileSync(headPath, 'utf8'));
process.stdout.write(JSON.stringify(newIssues(base, head).list));
