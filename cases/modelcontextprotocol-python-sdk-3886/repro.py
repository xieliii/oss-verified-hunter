from datetime import date
from decimal import Decimal
from enum import StrEnum

from inline_snapshot import snapshot
from mcp_types import CallToolResult

from mcp.server.mcpserver.utilities.func_metadata import func_metadata


class Color(StrEnum):
    BLUE = "blue"
    RED = "red"


def test_enum_annotation_preserves_the_serialized_result() -> None:
    """Issue #3886 expects a scalar enum to retain the SDK's structured result wrapper."""

    def color() -> Color:
        return Color.BLUE

    metadata = func_metadata(color)
    result = metadata.convert_result(color())

    assert isinstance(result, CallToolResult)
    assert result.structured_content is not None
    assert result.model_dump(mode="json", exclude_none=True) == snapshot(
        {
            "content": [{"type": "text", "text": "blue"}],
            "structured_content": {"result": "blue"},
            "is_error": False,
            "result_type": "complete",
        }
    )
    assert metadata.output_schema is not None


def test_decimal_annotation_preserves_trailing_zeroes_in_structured_content() -> None:
    """Issue #3886 expects a Decimal to retain the SDK's structured result wrapper."""

    def length() -> Decimal:
        return Decimal("12.30")

    metadata = func_metadata(length)
    result = metadata.convert_result(length())

    assert isinstance(result, CallToolResult)
    assert result.structured_content is not None
    assert result.model_dump(mode="json", exclude_none=True) == snapshot(
        {
            "content": [{"type": "text", "text": '"12.30"'}],
            "structured_content": {"result": "12.30"},
            "is_error": False,
            "result_type": "complete",
        }
    )
    assert metadata.output_schema is not None


def test_date_annotation_preserves_the_iso_date_in_structured_content() -> None:
    """Issue #3886 expects an annotated date to retain the SDK's structured result wrapper."""

    def day() -> date:
        return date(2024, 2, 29)

    metadata = func_metadata(day)
    result = metadata.convert_result(day())

    assert isinstance(result, CallToolResult)
    assert result.structured_content is not None
    assert result.model_dump(mode="json", exclude_none=True) == snapshot(
        {
            "content": [{"type": "text", "text": '"2024-02-29"'}],
            "structured_content": {"result": "2024-02-29"},
            "is_error": False,
            "result_type": "complete",
        }
    )
    assert metadata.output_schema is not None
