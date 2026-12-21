from tabulate import tabulate


def test_empty_dictionary_column_with_maxcolwidths():
    data = {"x": []}

    assert tabulate(data, headers="keys", maxcolwidths=100) == tabulate(data, headers="keys")
