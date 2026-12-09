# ADR 0001: Call the LLM only at intent-compile time; execution is deterministic

- Status: Accepted (implemented in M3)
- Date: 2026-12-08

## Context

To judge a PR against its intent, something has to understand natural-language intent ("make the Buy-now button blue"). An LLM is the obvious tool. Where the LLM sits in the pipeline determines three properties that reviewers care about:

- **Flakiness:** an LLM called on every run can give different verdicts for the same PR, and a reviewer cannot trust a tool that flips.
- **Cost:** CI re-runs on every push. Per-run LLM calls multiply cost by the number of pushes × viewports.
- **Reproducibility:** a verdict should be re-checkable later from stored artifacts.

## Options considered

1. **LLM-as-judge on every run.** The LLM looks at screenshots and intent and decides each time. Simplest to build. Non-deterministic, most expensive, hard to reproduce.
2. **LLM compiles intent once into a structured checklist; deterministic code turns the checklist into Playwright assertions; re-runs replay the assertions.** More upfront engineering (a schema and an assertion vocabulary). Deterministic and cheap on re-run.
3. **No LLM; the user writes assertions by hand.** Fully deterministic, but it defeats the purpose: nobody writes assertions for every agent PR.

## Decision

Option 2. The LLM is called once per `(intent text, base SHA)`. Its output is a schema-validated JSON checklist, cached under that key. Translating the checklist into assertions is ordinary, tested code. The optional vision-model layer (L4) is the one exception; it is limited to ambiguous regions, and its verdicts are cached by `(crop hashes, prompt version)` so that re-runs stay deterministic.

## Consequences

- Re-runs of an unchanged PR make **0** LLM calls; this is measured in the determinism experiment.
- The assertion vocabulary limits what can be checked. Intent outside it is reported as "unverifiable", never silently passed. How often this happens is tracked as a metric.
- If the intent text is edited, the cache key changes, and the checklist is recompiled once.
- Risk: the compile step itself can be wrong (bad locator, wrong expectation). Mitigation: the checklist is posted in the PR comment so the human can see what was checked.

## Implementation notes (M3)

- Checks map 1:1 onto Playwright's built-in assertions (`to_have_css`, `to_have_text`, `to_contain_text`, `to_be_visible`, `to_be_hidden`, `to_have_attribute`, `to_have_accessible_name`), and targets onto its built-in locators (`get_by_test_id`, `get_by_role`, `get_by_text`). We do not define assertion semantics of our own.
- The schema is a Pydantic model; the Anthropic SDK's `messages.parse(output_format=...)` sends it as a structured-output constraint and validates the reply.
- Values are normalized by code, not the model (e.g. `#2563eb` → `rgb(37, 99, 235)`).
- Cache key: sha256(intent, base-page summary, prompt version, model). Model `claude-opus-5-5`, effort `medium` (explicit), server-side refusal fallback `fallbacks: "default"`.
- Each check also runs on base: a check already true before the PR is reported as *not discriminating*.
