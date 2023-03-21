from datetime import datetime
from decimal import Decimal
from typing import NamedTuple, Optional


class Account(NamedTuple):
    id: int
    name: str
    opened: Optional[datetime] = None
    closed: Optional[datetime] = None


class Posting(NamedTuple):
    id: Optional[int]
    timestamp: datetime
    key: bytes | None
    account_id: int
    payee: Optional[str]
    description: Optional[str]
    amount: Decimal
    currency: str
    cost_amount: Decimal
    cost_currency: str
    transaction_id: Optional[int] = None
    source_id: Optional[int] = None


class Source(NamedTuple):
    id: int
    filename: str
    sha256: str


class Transaction(NamedTuple):
    id: Optional[int]
