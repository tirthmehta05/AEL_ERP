import pytest

from src.data_entry.models.weight_receipt_models import is_building_core_entry


@pytest.mark.parametrize("entry_type, expected", [
    ("Building Core", True),
    ("Building Core (Manual)", True),   # the challan missed these: it matched the exact text only
    ("Loose Strips", False),
    ("Loose Strips (Manual)", False),
    (None, False),
    (float("nan"), False),
])
def test_is_building_core_entry(entry_type, expected):
    assert is_building_core_entry(entry_type) is expected
