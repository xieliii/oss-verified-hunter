import pytest

from rich.text import Text


@pytest.mark.parametrize("align", ["left", "center", "right"])
def test_alignment_respects_cell_width(align):
    text = Text("x")
    text.align(align, 6, character="界")
    assert text.cell_len == 6
