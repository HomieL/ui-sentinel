"""compiler.py with a fake Anthropic client: no network, no credentials, no cost.

The fake records every request, so the tests can assert HOW MANY LLM calls
happened (the replay claim: 0 on a cache hit) and WHAT was sent.
"""

from types import SimpleNamespace

import pytest
from helpers import element

from ui_sentinel.checklist import Check, Checklist, ExpectedChange, Target
from ui_sentinel.compiler import (
    FALLBACK_BETA,
    MODEL,
    SYSTEM_PROMPT,
    CompileError,
    cache_key,
    compile_intent,
    estimate_cost,
    summarize_page,
)
from ui_sentinel.models import RenderResult


def blue_button_checklist(color="#2563eb"):
    return Checklist(expected_changes=[ExpectedChange(
        id="EC1", description="Buy now button is brand blue", target=Target(test_id="buy-button"),
        check=Check(kind="css", property="background-color", value=color), viewports=["desktop", "tablet", "mobile"],
    )], unverifiable=[])


class FakeClient:
    """Stands in for anthropic.Anthropic(); only beta.messages.parse is used."""

    def __init__(self, checklist=None, stop_reason="end_turn", model=MODEL):
        self.calls = []
        self._checklist = checklist if checklist is not None else blue_button_checklist()
        self._stop_reason = stop_reason
        self._model = model
        self.beta = SimpleNamespace(messages=SimpleNamespace(parse=self._parse))

    def _parse(self, **request):
        self.calls.append(request)
        return SimpleNamespace(
            stop_reason=self._stop_reason, stop_details=None, model=self._model,
            parsed_output=None if self._stop_reason == "refusal" else self._checklist.model_copy(deep=True),
            usage=SimpleNamespace(input_tokens=1000, output_tokens=200),
        )


def test_first_compile_calls_the_llm_once_and_replay_calls_it_zero_times(tmp_path):
    client = FakeClient()
    first = compile_intent("Make Buy now blue", "page summary", tmp_path, client=client)
    second = compile_intent("Make Buy now blue", "page summary", tmp_path, client=client)
    assert len(client.calls) == 1
    assert (first.cache_hit, second.cache_hit) == (False, True)
    assert first.checklist == second.checklist
    assert (second.input_tokens, second.output_tokens, second.cost_usd) == (0, 0, 0.0)


def test_cached_replay_needs_no_client_at_all(tmp_path):
    compile_intent("Make Buy now blue", "page summary", tmp_path, client=FakeClient())
    # client=None would construct a real anthropic client on a miss; on a hit it must not be needed.
    result = compile_intent("Make Buy now blue", "page summary", tmp_path, client=None)
    assert result.cache_hit


def test_changing_the_intent_or_the_page_recompiles(tmp_path):
    client = FakeClient()
    compile_intent("Make Buy now blue", "page v1", tmp_path, client=client)
    compile_intent("Make Buy now green", "page v1", tmp_path, client=client)
    compile_intent("Make Buy now blue", "page v2", tmp_path, client=client)
    assert len(client.calls) == 3
    # Whitespace around the intent is not a different intent.
    compile_intent("  Make Buy now blue\n", "page v1", tmp_path, client=client)
    assert len(client.calls) == 3


def test_the_request_uses_structured_output_fallbacks_and_pinned_settings(tmp_path):
    client = FakeClient()
    compile_intent("Make Buy now blue", "PAGE-SUMMARY", tmp_path, client=client)
    [request] = client.calls
    assert request["model"] == MODEL
    assert request["output_format"] is Checklist
    assert request["betas"] == [FALLBACK_BETA] and request["fallbacks"] == "default"
    assert request["output_config"] == {"effort": "medium"}
    assert request["system"] == SYSTEM_PROMPT
    content = request["messages"][0]["content"]
    assert "<intent>\nMake Buy now blue\n</intent>" in content and "PAGE-SUMMARY" in content


def test_colors_are_normalized_before_caching(tmp_path):
    result = compile_intent("Make Buy now blue", "page", tmp_path, client=FakeClient())
    assert result.checklist.expected_changes[0].check.value == "rgb(37, 99, 235)"
    replay = compile_intent("Make Buy now blue", "page", tmp_path, client=FakeClient())
    assert replay.checklist.expected_changes[0].check.value == "rgb(37, 99, 235)"


def test_refusal_raises_and_caches_nothing(tmp_path):
    with pytest.raises(CompileError, match="declined"):
        compile_intent("Make Buy now blue", "page", tmp_path, client=FakeClient(stop_reason="refusal"))
    assert list(tmp_path.iterdir()) == []


def test_truncated_output_raises(tmp_path):
    with pytest.raises(CompileError, match="max_tokens"):
        compile_intent("Make Buy now blue", "page", tmp_path, client=FakeClient(stop_reason="max_tokens"))


def test_cost_uses_the_model_that_actually_answered(tmp_path):
    result = compile_intent("Make Buy now blue", "page", tmp_path, client=FakeClient())
    assert result.cost_usd == pytest.approx((1000 * 4.00 + 200 * 20.00) / 1_000_000)
    # A fallback model with an unknown price gives None rather than a wrong number.
    other = compile_intent("other intent", "page", tmp_path, client=FakeClient(model="some-future-model"))
    assert other.cost_usd is None
    assert estimate_cost("claude-opus-5-5", 1_000_000, 0) == 4.00


def test_cache_key_is_stable_and_sensitive():
    assert cache_key("a", "p") == cache_key("a", "p")
    assert cache_key("a", "p") != cache_key("a", "p", prompt_version="999")
    assert cache_key("a", "p") != cache_key("a", "p", model="other")


def test_page_summary_lists_visible_testids_with_text_and_attributes():
    render = RenderResult(
        viewport_name="desktop", viewport_width=1440, viewport_height=900, screenshot_path="",
        aria_snapshot='- button "Buy now"',
        elements=[
            element("testid=buy-button", text="Buy now", tag="button"),
            element("testid=wish", attributes={"aria-label": "Save"}, tag="button"),
            element("testid=hidden", visible=False),
            element("testid=item[2]", text="dup"),            # duplicate-key suffix: not a real test id
            element("body>div:nth-of-type(1)", text="no id"),  # no test id
        ],
        issues=[], page_width=1440, page_height=900)
    summary = summarize_page(render)
    assert '- button "Buy now"' in summary
    assert "- buy-button <button> text='Buy now'" in summary
    assert "- wish <button> (aria-label='Save')" in summary
    for absent in ("hidden", "item[2]", "no id"):
        assert absent not in summary
