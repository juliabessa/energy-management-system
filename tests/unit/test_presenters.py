from decimal import Decimal

import pytest

from ems.api.presenters import floor_kw


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (133.33333333333334, "133.33"),
        (0.29, "0.29"),  # 0.29 * 100 == 28.999999999999996 in float
        (50.0, "50.00"),
        (0.009, "0.00"),
        (199.999999, "199.99"),
        (0.0, "0.00"),
    ],
)
def test_floor_kw_rounds_down_to_hundredths(value, expected):
    assert floor_kw(value) == Decimal(expected)
