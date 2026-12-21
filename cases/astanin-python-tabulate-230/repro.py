import pytest

from tabulate import SEPARATING_LINE, tabulate


@pytest.mark.parametrize("tablefmt", ["mixed_grid", "simple_outline"])
def test_separators_span_the_rendered_table(tablefmt):
    rows = [
        ["Mean-Squared Current Error", "∑ΔI² / N", "0.00000000000000000032486767 A²"],
        [
            "Mean-Squared Voltage Error",
            "∑ΔV² / N",
            "0.00000000000000000000000019092038 V p.u.²",
        ],
        SEPARATING_LINE,
        ["Mean-Absolute Current Error", "∑|ΔI| / N", "0.00000000021306265 A"],
        ["Mean-Absolute Voltage Error", "∑|ΔV| / N", "0.000000000000341719 V p.u."],
    ]

    rendered = tabulate(rows, headers=["Summarizing Error", "Formula", "Value"], tablefmt=tablefmt)

    assert SEPARATING_LINE not in rendered
    assert len({len(line) for line in rendered.splitlines()}) == 1
