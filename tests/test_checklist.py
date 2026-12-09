import pytest
from pydantic import ValidationError

from ui_sentinel.checklist import Check, Checklist, ExpectedChange, Target, hex_to_rgb, normalize


def test_hex_colors_convert_to_computed_style_form():
    assert hex_to_rgb("#2563eb") == "rgb(37, 99, 235)"
    assert hex_to_rgb("#FFF") == "rgb(255, 255, 255)"


def test_target_requires_exactly_one_strategy():
    Target(test_id="buy-button")
    Target(role="button", name="Buy now")
    with pytest.raises(ValidationError):
        Target()                                         # none
    with pytest.raises(ValidationError):
        Target(test_id="buy-button", text="Buy now")     # two
    with pytest.raises(ValidationError):
        Target(text="Buy now", name="Buy now")           # name without role


def test_check_requires_its_fields():
    Check(kind="visible")
    with pytest.raises(ValidationError):
        Check(kind="css", value="red")                   # missing property
    with pytest.raises(ValidationError):
        Check(kind="text")                               # missing value


def test_normalize_converts_only_css_color_values_and_does_not_mutate_input():
    checklist = Checklist(expected_changes=[
        ExpectedChange(id="EC1", description="blue button", target=Target(test_id="buy-button"),
                       check=Check(kind="css", property="background-color", value="#2563eb"),
                       viewports=["desktop", "mobile"]),
        ExpectedChange(id="EC2", description="text", target=Target(test_id="title"),
                       check=Check(kind="text", value="#2563eb"), viewports=["desktop"]),
    ], unverifiable=[])
    result = normalize(checklist)
    assert result.expected_changes[0].check.value == "rgb(37, 99, 235)"
    assert result.expected_changes[1].check.value == "#2563eb"   # not a CSS check: untouched
    assert checklist.expected_changes[0].check.value == "#2563eb"  # original unchanged


def test_target_description_is_stable():
    assert Target(test_id="price").describe() == "testid=price"
    assert Target(role="button", name="Buy now").describe() == 'role=button[name="Buy now"]'
