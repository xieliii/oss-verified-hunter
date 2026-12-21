import pytest

from itemloaders import ItemLoader
from itemloaders.processors import TakeFirst


@pytest.mark.parametrize("value", [0, False])
def test_add_value_preserves_scalar_from_input_processor(value):
    class FirstValueLoader(ItemLoader):
        default_input_processor = TakeFirst()

    loader = FirstValueLoader(item={})
    loader.add_value("field", [value, 1])
    item = loader.load_item()
    assert item == {"field": [value]}
    assert item["field"][0] is value


def test_replace_value_keeps_zero_and_drops_no_result():
    class FirstValueLoader(ItemLoader):
        field_in = TakeFirst()

    loader = FirstValueLoader()
    loader.add_value("field", 1)
    loader.replace_value("field", [0])
    assert loader.get_collected_values("field") == [0]
    loader.replace_value("field", ["", None])
    assert loader.get_collected_values("field") == []


def test_empty_input_processor_result_does_not_add_field():
    class FirstValueLoader(ItemLoader):
        field_in = TakeFirst()

    loader = FirstValueLoader()
    loader.add_value("field", ["", None])
    assert loader.load_item() == {}
