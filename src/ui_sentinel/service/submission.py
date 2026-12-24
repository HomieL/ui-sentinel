"""What a client submits to the service, validated, plus its idempotency key."""

from __future__ import annotations

import hashlib
import json
from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator

from ui_sentinel.checklist import Checklist

MAX_PAGES = 20
MAX_INTENT_CHARS = 10_000


class CheckSubmission(BaseModel):
    repo: str = Field(pattern=r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", description="owner/name")
    pr_number: int = Field(ge=1)
    head_sha: str = Field(pattern=r"^[0-9a-f]{7,40}$")
    base_url: str = Field(description="where the PR's base version is served, e.g. the production URL")
    head_url: str = Field(description="where the PR's head version is served, e.g. a preview deployment")
    intent: str = Field(min_length=1, max_length=MAX_INTENT_CHARS)
    pages: list[str] = Field(default_factory=lambda: ["/"], min_length=1, max_length=MAX_PAGES)
    # Optional hand-written checklist: skips the LLM compile step entirely.
    checklist: Checklist | None = None

    @field_validator("base_url", "head_url")
    @classmethod
    def http_url(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("must be an http(s) URL with a host")
        return value.rstrip("/")

    @field_validator("pages")
    @classmethod
    def paths(cls, value: list[str]) -> list[str]:
        for page in value:
            # A path only: no scheme/host, so a job can never point the browser at a third host.
            if not page.startswith("/") or "://" in page or page.startswith("//"):
                raise ValueError(f"page {page!r} must be a path starting with '/'")
        return value

    def allowed_hosts(self) -> tuple[str, ...]:
        """The only hosts the sandboxed browser may load for this job (ADR 0004, decision 4)."""
        return tuple(sorted({urlparse(self.base_url).hostname, urlparse(self.head_url).hostname}))

    def idempotency_key(self) -> str:
        """Same inputs -> same key -> same job (ADR 0004, decision 2).

        Field order is fixed by sort_keys, so the key does not depend on how
        the client ordered its JSON. Page order DOES matter (it is the report order).
        """
        payload = json.dumps({
            "repo": self.repo.lower(), "pr_number": self.pr_number, "head_sha": self.head_sha,
            "base_url": self.base_url, "head_url": self.head_url, "intent": self.intent.strip(),
            "pages": self.pages, "checklist": self.checklist.model_dump() if self.checklist else None,
        }, sort_keys=True)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()
