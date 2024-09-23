from datetime import datetime
from decimal import Decimal
import re
from typing import NamedTuple, Optional


class Account(NamedTuple):
    id: int
    name: str
    opened: Optional[datetime] = None
    closed: Optional[datetime] = None

    @property
    def abbr(self):
        return re.sub(r"(\w)\w+:", r"\1:", self.name)


class Assertion(NamedTuple):
    id: Optional[int]
    timestamp: datetime
    account_id: int | None
    amount: Decimal
    currency: str


class Posting(NamedTuple):
    id: Optional[int]
    timestamp: datetime
    key: bytes | None
    account_id: int | None
    payee: Optional[str]
    description: Optional[str]
    amount: Decimal
    currency: str
    cost_amount: Decimal
    cost_currency: str
    transaction_id: Optional[int] = None
    source_id: Optional[int] = None
    pending: bool = False

    def __str__(self) -> str:
        return f"""{self.timestamp} '{self.payee}' "{self.description}" {self.currency}{self.amount}"""


class Source(NamedTuple):
    id: int
    filename: str
    sha256: str


class Transaction(NamedTuple):
    id: Optional[int]
