from tqdm import tqdm


def test_fractional_unit_scale():
    meter = tqdm.format_meter(1, 7, 1, unit_scale=1 / 7)
    assert ' 0.143/1.0 ' in meter


def test_fractional_scale_preserves_raw_fields():
    meter = tqdm.format_meter(1, 2, 1, unit_scale=1 / 7,
                              bar_format='{n_fmt}/{total_fmt} ({n:.6f}/{total:.6f})')
    assert meter == '0.143/0.286 (0.142857/0.285714)'


def test_fractional_scale_without_total():
    meter = tqdm.format_meter(1, None, 1, unit_scale=1 / 7, bar_format='{n_fmt}/{total_fmt}')
    assert meter == '0.143/?'


def test_unscaled_and_whole_counts_keep_precision():
    fmt = '{n_fmt}/{total_fmt}'
    assert tqdm.format_meter(1 / 7, 2, 1, bar_format=fmt) == f'{1 / 7}/2'
    assert tqdm.format_meter(1, 7, 1, unit_scale=1000000, bar_format=fmt) == '1000000/7000000'
    assert tqdm.format_meter(7, 7, 1, unit_scale=1 / 7, bar_format=fmt) == '1.0/1.0'


def test_scaled_counts_keep_whole_digits_and_small_steps():
    fmt = '{n_fmt}/{total_fmt}'
    assert tqdm.format_meter(1234, 9999, 1, unit_scale=0.1, bar_format=fmt) == '123.4/999.9'
    assert tqdm.format_meter(1, 2, 1, unit_scale=1 / 700000, bar_format=fmt) == '1.43e-6/2.86e-6'
