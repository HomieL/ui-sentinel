import pytest
from pydantic import ValidationError

from ui_sentinel.service.submission import CheckSubmission


def submission(**overrides):
    fields = dict(repo="HomieL/trace-run", pr_number=42, head_sha="9f1ec66", base_url="https://trace.run",
                  head_url="https://pr-42.preview.trace.run/", intent="Make the Buy now button blue",
                  pages=["/", "/pricing"])
    return CheckSubmission(**{**fields, **overrides})


def test_valid_submission_normalizes_trailing_slashes_and_lists_its_hosts():
    s = submission()
    assert s.head_url == "https://pr-42.preview.trace.run"
    assert s.allowed_hosts() == ("pr-42.preview.trace.run", "trace.run")


@pytest.mark.parametrize("field,value", [
    ("repo", "no-slash"), ("pr_number", 0), ("head_sha", "XYZ"), ("base_url", "ftp://x"),
    ("head_url", "not a url"), ("intent", ""), ("pages", []), ("pages", ["https://evil.example/"]),
    ("pages", ["//evil.example/x"]), ("pages", ["relative"]),
])
def test_invalid_fields_are_rejected(field, value):
    with pytest.raises(ValidationError):
        submission(**{field: value})


def test_idempotency_key_ignores_presentation_but_not_content():
    key = submission().idempotency_key()
    assert key == submission(head_url="https://pr-42.preview.trace.run").idempotency_key()   # trailing slash
    assert key == submission(intent="  Make the Buy now button blue \n").idempotency_key()   # whitespace
    assert key == submission(repo="homiel/TRACE-RUN".replace("TRACE-RUN", "trace-run")).idempotency_key()  # owner case
    for changed in (dict(head_sha="abcdef1"), dict(pr_number=43), dict(intent="other"), dict(pages=["/pricing", "/"]),
                    dict(base_url="https://staging.trace.run")):
        assert submission(**changed).idempotency_key() != key, changed
