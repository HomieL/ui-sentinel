# User interviews: engineers who use AI to write front-end code

- Goal: find out whether AI-authored UI PRs cause review pain, and **which** pain, before building more. Target: 5 interviews, ~30 minutes each.
- Who: engineers who merge AI-authored front-end changes at least weekly (Cursor, Claude Code, Copilot agent, Codex, etc.). Aim for a mix of company size and of solo vs. team.
- Rules:
  - Ask about **past behavior**, not hypotheticals ("last time…", not "would you…").
  - Do not pitch UI Sentinel until the last section.
  - Ask for permission before recording; take notes the same day.

## 1. Context (3 min)

1. What do you build, and what share of your front-end changes now start with an AI agent?
2. Walk me through the last AI-authored UI change you merged. Where did the intent come from (a ticket, a chat prompt, a design)?

## 2. Review today (10 min)

3. How did you check that change before merging? Walk me through every step: did you open it in a browser, check mobile, look at screenshots?
4. How long did that take, compared with reviewing a human-written PR of the same size?
5. Do you run any visual-regression tool (Chromatic, Percy, Argos, Playwright screenshots…)? What happens when it flags a diff? How often do you approve without looking closely?

## 3. Failures (10 min)

6. Tell me about the last time an AI UI change broke something that wasn't part of the request. How was it found, and by whom? How long after the merge?
7. Tell me about a time the agent said it did something but didn't actually do it, or only did it on some screens or breakpoints. How did you notice?
8. Which of these happened to you in the last month: layout shift, text truncation, overlap, broken breakpoint, dark-mode/theme regression, accessibility regression, a broken interaction? Which one hurt most?

## 4. Tools and trust (5 min)

9. Have you tried any tool that claims to tell intended changes from regressions (Percy's review agent, UI Verify, QA Wolf, Argos with an agent)? What made you trust it or stop trusting it?
10. If a tool flagged 10 things on a PR, how many false alarms would make you stop reading its comments?

## 5. Close (2 min)

11. (Short description of the idea; show one mock PR comment.) What would you need to see in this comment to act on it without opening the browser yourself?
12. Can I send you a follow-up when there's something to try on one of your repos? Who else should I talk to?

## Note template (one file per interview, no names, in `docs/research/interviews/`)

```
ID: P1   Date:   Role/company size:   Agent tools used:
Review steps today:
Last unrequested breakage (what / found by / delay):
Last "claimed but not done" case:
Tools tried + trust verdict:
False-alarm tolerance:
Quotes (verbatim):
Surprises / things that contradict my assumptions:
```
