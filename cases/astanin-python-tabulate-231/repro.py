from tabulate import SEPARATING_LINE, tabulate


def test_psql_separator_after_numeric_strings():
    rows = [["1", "one"], [1_000, "one K"], SEPARATING_LINE, [1_000_000, "one M"]]

    rendered = tabulate(rows, tablefmt="psql")

    assert rendered.splitlines()[3] == "|---------+-------|"
