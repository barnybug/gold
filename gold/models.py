from datetime import date
from decimal import Decimal
from typing import NamedTuple, Optional


class Account(NamedTuple):
    id: int
    name: str


class Posting(NamedTuple):
    id: Optional[int]
    key: bytes
    account_id: int
    date: date
    payee: Optional[str]
    description: Optional[str]
    amount: Decimal
    currency: str
    cost_amount: Decimal
    cost_currency: str
    transaction_id: Optional[int] = None
    txref: Optional[str] = None
    source_id: Optional[int] = None


class Source(NamedTuple):
    id: int
    filename: str
    sha256: str


class Transaction(NamedTuple):
    id: Optional[int]
