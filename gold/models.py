from datetime import datetime
from decimal import Decimal
import re
from typing import NamedTuple, Optional


class Account(NamedTuple):
    id: int
    name: str
    opened: datetime | None = None
    closed: datetime | None = None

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


class Source(NamedTuple):
    id: int
    filename: str
    sha256: str


class Transaction(NamedTuple):
    id: int | None
