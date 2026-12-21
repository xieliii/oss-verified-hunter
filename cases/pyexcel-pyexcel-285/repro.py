from datetime import timedelta

import pyexcel as pe


def test_book_texttable_keeps_durations_longer_than_a_day():
    rows = [["Duration"], [timedelta(hours=25, minutes=3)]]
    rendered = pe.save_book_as(
        bookdict={"Sheet1": rows}, dest_file_type="texttable"
    ).getvalue()
    assert "1 day, 1:03:00" in rendered
    assert rows[1][0] == timedelta(hours=25, minutes=3)
