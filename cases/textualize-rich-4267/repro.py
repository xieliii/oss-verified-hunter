import pytest

from rich.markup import render


@pytest.mark.parametrize(
    ("variant", "emoji", "code", "expected"),
    [
        ("emoji", True, ":warning:", "⚠\ufe0f"),
        ("text", True, ":warning:", "⚠\ufe0e"),
        (None, True, ":warning:", "⚠"),
        ("emoji", True, ":warning-text:", "⚠\ufe0e"),
        ("emoji", False, ":warning:", ":warning:"),
    ],
)
def test_tagged_markup_respects_emoji_variant(variant, emoji, code, expected):
    text = render(f"[bold]{code}[/bold]", emoji=emoji, emoji_variant=variant)
    assert text.plain == expected


def test_explicit_variant_and_style_boundaries():
    text = render("A[bold]:warning:[/bold]:warning-text:", emoji_variant="emoji")
    assert text.plain == "A⚠\ufe0f⚠\ufe0e"
    assert [(span.start, span.end, span.style) for span in text.spans] == [
        (1, 3, "bold")
    ]


@pytest.mark.parametrize(
    ("variant", "selector"),
    [(None, "\ufe0f"), ("emoji", "\ufe0f"), ("text", "\ufe0e")],
)
def test_alias_with_an_existing_selector(variant, selector):
    # The alias already contains the emoji presentation selector.
    expected = "🧜\u200d♀" + selector
    plain = render(":mermaid:", emoji_variant=variant)
    tagged = render("[bold]:mermaid:[/bold]!", emoji_variant=variant)
    assert plain.plain == expected
    assert tagged.plain == expected + "!"
    assert tagged.spans[0].end == len(expected)


def test_explicit_selector_replaces_the_embedded_default():
    name = ":mermaid-text:"
    assert render(f"[i]{name}[/i]", emoji_variant="emoji").plain == "🧜\u200d♀\ufe0e"
