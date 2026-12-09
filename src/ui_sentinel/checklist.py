"""The compiled form of a PR's intent: a list of checks Playwright can run.

The LLM writes this (compiler.py) ONCE per (intent, base page); after that it
is plain data, cached on disk and replayed deterministically (verify.py).

Design rule: every check maps 1:1 onto a built-in Playwright assertion and
every target onto a built-in Playwright locator. We do not invent assertion
semantics; Playwright's are documented and widely used. See docs/adr/0001.

Pydantic validates whatever the LLM returns against this schema, and the
Anthropic SDK sends the same schema as a structured-output constraint.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, model_validator

ViewportName = Literal["desktop", "tablet", "mobile"]

# Each kind maps to exactly one Playwright LocatorAssertions method (verify.py).
CheckKind = Literal[
    "css",              # expect(locator).to_have_css(property, value)
    "text",             # expect(locator).to_have_text(value)
    "contains_text",    # expect(locator).to_contain_text(value)
    "visible",          # expect(locator).to_be_visible()
    "hidden",           # expect(locator).to_be_hidden()
    "attribute",        # expect(locator).to_have_attribute(property, value)
    "accessible_name",  # expect(locator).to_have_accessible_name(value)
]

# Kinds that need `property` / `value`; used by the validator below.
NEEDS_PROPERTY = {"css", "attribute"}
NEEDS_VALUE = {"css", "text", "contains_text", "attribute", "accessible_name"}


class Target(BaseModel):
    """How to find the element. Exactly one strategy: test id, OR role + name, OR exact text."""

    test_id: str | None = Field(None, description="value of the element's data-testid attribute")
    role: str | None = Field(None, description="ARIA role, e.g. 'button', 'link', 'heading'")
    name: str | None = Field(None, description="accessible name, used together with role")
    text: str | None = Field(None, description="exact visible text, only if no test id or role fits")

    @model_validator(mode="after")
    def exactly_one_strategy(self) -> "Target":
        strategies = [self.test_id is not None, self.role is not None, self.text is not None]
        if sum(strategies) != 1:
            raise ValueError("target needs exactly one of: test_id, role (+name), text")
        if self.name is not None and self.role is None:
            raise ValueError("'name' is only valid together with 'role'")
        return self

    def describe(self) -> str:
        if self.test_id is not None:
            return f"testid={self.test_id}"
        if self.role is not None:
            return f"role={self.role}" + (f'[name="{self.name}"]' if self.name else "")
        return f'text="{self.text}"'


class Check(BaseModel):
    kind: CheckKind
    property: str | None = Field(None, description="CSS property (css) or attribute name (attribute)")
    value: str | None = Field(None, description="expected value; CSS colors as written in the intent are fine")

    @model_validator(mode="after")
    def required_fields_present(self) -> "Check":
        if self.kind in NEEDS_PROPERTY and not self.property:
            raise ValueError(f"check kind '{self.kind}' needs 'property'")
        if self.kind in NEEDS_VALUE and self.value is None:
            raise ValueError(f"check kind '{self.kind}' needs 'value'")
        return self


class ExpectedChange(BaseModel):
    id: str = Field(description="short id, e.g. 'EC1'")
    description: str = Field(description="the requirement in plain words, quoting the intent")
    target: Target
    check: Check
    viewports: list[ViewportName] = Field(description="viewports where the intent requires this to hold")


class Unverifiable(BaseModel):
    """A requirement in the intent that no check kind above can express. Reported, never silently dropped."""

    requirement: str
    reason: str


class Checklist(BaseModel):
    expected_changes: list[ExpectedChange]
    unverifiable: list[Unverifiable]


# ---------- deterministic normalization (code, not the LLM) ----------

_HEX_COLOR = re.compile(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def hex_to_rgb(value: str) -> str:
    """'#2563eb' -> 'rgb(37, 99, 235)', the form getComputedStyle (and to_have_css) uses."""
    digits = _HEX_COLOR.match(value.strip()).group(1)
    if len(digits) == 3:
        digits = "".join(character * 2 for character in digits)
    red, green, blue = (int(digits[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgb({red}, {green}, {blue})"


def normalize(checklist: Checklist) -> Checklist:
    """Rewrite values into the exact form the browser reports.

    Why: the intent says "#2563eb", but the computed style is "rgb(37, 99, 235)".
    Converting here (deterministic code) means the LLM never has to do color
    arithmetic, and a wrong conversion can't come from a model.
    """
    normalized = checklist.model_copy(deep=True)
    for change in normalized.expected_changes:
        check = change.check
        if check.kind == "css" and check.property and "color" in check.property and check.value:
            if _HEX_COLOR.match(check.value.strip()):
                check.value = hex_to_rgb(check.value)
    return normalized
