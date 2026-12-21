import io

import pytest

from rich.console import Console
from rich.file_proxy import FileProxy


@pytest.mark.parametrize("text", ["", "abc", "界🙂", "hello\n", "a\nb"])
def test_write_reports_input_character_count(text):
    stream = io.StringIO()
    proxy = FileProxy(Console(file=stream), stream)
    assert proxy.write(text) == len(text)


def test_character_count_does_not_change_buffering():
    stream = io.StringIO()
    proxy = FileProxy(Console(file=stream), stream)
    assert proxy.write("ab") == 2
    assert stream.getvalue() == ""
    assert proxy.write("c\nd\n界") == 5
    assert stream.getvalue() == "abc\nd\n"
    proxy.flush()
    assert stream.getvalue() == "abc\nd\n界\n"
