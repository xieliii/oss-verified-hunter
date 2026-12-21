import pytest

from tabulate import tabulate


@pytest.mark.parametrize("tablefmt", ["fancy_outline", "rounded_outline"])
@pytest.mark.parametrize("separator", [" ", "\n"])
def test_wrapped_outline_cells_keep_their_borders(tablefmt, separator):
    words = ["redred", "redred", "redredr", "edredred", "redredred"]
    rows = [
        [separator.join(words), 1.2, 0],
        ["green", 1, 1],
        ["red", 0, 2],
        ["green", 1, 3],
        ["red", 2, 4],
    ]

    rendered = tabulate(
        rows,
        headers=["color", "value", "row"],
        showindex="always",
        tablefmt=tablefmt,
        maxcolwidths=10,
    )

    lines = rendered.splitlines()
    assert len({len(line) for line in lines}) == 1
    assert [line.split("│")[2].strip() for line in lines[3:8]] == words
