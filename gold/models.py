from datetime import datetime
from decimal import Decimal
from typing import NamedTuple, Optional


class Account(NamedTuple):
    id: int
    name: str


class Posting(NamedTuple):
    id: Optional[int]
    timestamp: datetime
    key: bytes
    account_id: int
    payee: Optional[str]
    description: Optional[str]
    amount: Decimal
    currency: str
    cost_amount: Optional[Decimal]
    cost_currency: Optional[str]
    transaction_id: Optional[int] = None
    source_id: Optional[int] = None


class Source(NamedTuple):
    id: int
    filename: str
    sha256: str


class Transaction(NamedTuple):
    id: Optional[int]
