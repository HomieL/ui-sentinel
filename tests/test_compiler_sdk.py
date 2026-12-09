"""compile_intent through the REAL Anthropic SDK, with the network replaced by a mock transport.

test_compiler.py's fake client proves how OUR code calls `parse`. This test
proves the real SDK accepts that call and turns it into the HTTP request we
expect (structured output schema + effort merged into output_config, the
fallback beta header, fallbacks="default"), and that it parses a response back
into a validated Checklist. No network, no credentials, no cost.
"""

import json

import anthropic
import httpx2

from ui_sentinel.checklist import Checklist
from ui_sentinel.compiler import FALLBACK_BETA, MODEL, compile_intent

CHECKLIST_JSON = {
    "expected_changes": [{
        "id": "EC1", "description": "Buy now is brand blue",
        "target": {"test_id": "buy-button", "role": None, "name": None, "text": None},
        "check": {"kind": "css", "property": "background-color", "value": "#2563eb"},
        "viewports": ["desktop", "tablet", "mobile"],
    }],
    "unverifiable": [{"requirement": "make it pop", "reason": "not measurable"}],
}


def mock_client(captured: list):
    def handler(request: httpx2.Request) -> httpx2.Response:
        captured.append(request)
        return httpx2.Response(200, json={
            "id": "msg_test", "type": "message", "role": "assistant", "model": MODEL,
            "content": [{"type": "text", "text": json.dumps(CHECKLIST_JSON)}],
            "stop_reason": "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 1234, "output_tokens": 210},
        })

    return anthropic.Anthropic(api_key="test-key", max_retries=0,
                               http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)))


def test_real_sdk_builds_the_expected_request_and_parses_the_checklist(tmp_path):
    captured = []
    result = compile_intent("Make Buy now our brand blue (#2563eb). Make it pop.", "PAGE", tmp_path,
                            client=mock_client(captured))

    # The request the SDK actually sent.
    [request] = captured
    body = json.loads(request.content)
    assert request.url.path == "/v1/messages"
    assert FALLBACK_BETA in request.headers["anthropic-beta"]
    assert body["model"] == MODEL
    assert body["fallbacks"] == "default"
    assert body["output_config"]["effort"] == "medium"
    schema = body["output_config"]["format"]
    assert schema["type"] == "json_schema"
    assert set(schema["schema"]["properties"]) == {"expected_changes", "unverifiable"}

    # The response parsed into our schema, then normalized.
    assert isinstance(result.checklist, Checklist)
    assert result.checklist.expected_changes[0].check.value == "rgb(37, 99, 235)"
    assert result.checklist.unverifiable[0].requirement == "make it pop"
    assert (result.input_tokens, result.output_tokens) == (1234, 210)
