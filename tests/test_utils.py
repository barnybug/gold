from datetime import datetime
import pytest

from gold import utils


@pytest.mark.parametrize(
    ["text", "expected"],
    [
        ("2023-01-02T03:04:05.678Z", datetime(2023, 1, 2, 3, 4, 5)),
        ("2023-01-02T03:04:05Z", datetime(2023, 1, 2, 3, 4, 5)),
        ("2023-01-02T04:04:05+01:00", datetime(2023, 1, 2, 3, 4, 5)),
        ("2023-01-02", datetime(2023, 1, 2)),
        ("20230102", datetime(2023, 1, 2)),
        ("02/01/2023", datetime(2023, 1, 2)),
    ],
)
def test_parse_timestamp(text, expected):
    assert utils.parse_timestamp(text) == expected
