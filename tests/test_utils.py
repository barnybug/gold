from datetime import datetime
from decimal import Decimal
import pytest

from gold import utils
from gold.utils import Position


@pytest.mark.parametrize(
    ["text", "expected"],
    [
        ("2023-01-02T03:04:05.678Z", datetime(2023, 1, 2, 3, 4, 5)),
        ("2023-01-02T03:04:05Z", datetime(2023, 1, 2, 3, 4, 5)),
        ("2023-01-02T04:04:05+01:00", datetime(2023, 1, 2, 3, 4, 5)),
        ("2023-01-02", datetime(2023, 1, 2)),
        ("2023-07-02", datetime(2023, 7, 2)),
        ("20230102", datetime(2023, 1, 2)),
        ("02/01/2023", datetime(2023, 1, 2)),
        ("2023-01-02T14:15:15.198576Z", datetime(2023, 1, 2, 14, 15, 15)),
        ("2023-01-02T14:15:15.1985766Z", datetime(2023, 1, 2, 14, 15, 15)),
        ("2024-07-30T15:03:16.246547", datetime(2024, 7, 30, 15, 3, 16)),
        ("2024-07-30T13:14:16.98303", datetime(2024, 7, 30, 13, 14, 16)),
    ],
)
def test_parse_timestamp(text, expected):
    assert utils.parse_timestamp(text) == expected


def test_position_add():
    p1 = Position({"GBP": Decimal(1)})
    p2 = Position({"GBP": Decimal(2)})
    p3 = Position({"USD": Decimal(3)})

    assert p1 + p2 == Position({"GBP": Decimal(3)})
    assert p1 + p3 == Position({"GBP": Decimal(1), "USD": Decimal(3)})


def test_position_sub():
    p1 = Position({"GBP": Decimal(1)})
    p2 = Position({"GBP": Decimal(2)})
    p3 = Position({"USD": Decimal(3)})

    assert p1 - p2 == Position({"GBP": Decimal(-1)})
    assert p1 - p3 == Position({"GBP": Decimal(1), "USD": Decimal(-3)})


@pytest.mark.parametrize(
    ["amount", "currency", "expected"],
    [
        ("1.5", "GBP", "£1.50"),
        ("-1.5", "GBP", "-£1.50"),
        ("0.0042", "ACME", "0.0042 ACME"),
        ("0.00000001", "ACME", "0.00000001 ACME"),
    ],
)
def test_format_amount(amount, currency, expected):
    assert utils.format_amount(Decimal(amount), currency) == expected
