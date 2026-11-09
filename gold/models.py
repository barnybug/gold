import re
from datetime import datetime
from decimal import Decimal
from typing import NamedTuple, Optional


class Account(NamedTuple):
    id: int
    name: str
    opened: datetime | None = None
    closed: datetime | None = None
    external: bool = False

    @property
    def abbr(self):
        return re.sub(r"(\w)\w+:", r"\1:", self.name)


class Assertion(NamedTuple):
    id: int | None
    timestamp: datetime
    account_id: int | None
    amount: Decimal
    currency: str


class Posting(NamedTuple):
    id: int | None
    timestamp: datetime
    key: bytes | None
    account_id: int | None
    payee: str | None
    description: str | None
    amount: Decimal
    currency: str
    cost_amount: Decimal
    cost_currency: str
    transaction_id: int | None = None
    source_id: int | None = None
    pending: bool = False

    def __str__(self) -> str:
        return f"""{self.timestamp} '{self.payee}' "{self.description}" {self.currency}{self.amount}"""


def simple_posting(timestamp: datetime, amount: Decimal, currency: str, description: str):
    return Posting(
        id=None,
        key=None,
        account_id=None,
        timestamp=timestamp,
        payee=None,
        description=description,
        amount=amount,
        currency=currency,
        cost_amount=amount,
        cost_currency=currency,
        transaction_id=None,
        source_id=None,
    )


class Source(NamedTuple):
    id: int
    filename: str
    sha256: str


class Transaction(NamedTuple):
    id: int | None
