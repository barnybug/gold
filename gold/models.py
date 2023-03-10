from datetime import date
from decimal import Decimal
from typing import NamedTuple, Optional


class Posting(NamedTuple):
    id: Optional[int]
    key: bytes
    account_id: int
    date: date
    payee: Optional[str]
    description: Optional[str]
    amount: Decimal
    currency: str
    transaction_id: Optional[int] = None


class Account(NamedTuple):
    id: int
    name: str


class Transaction(NamedTuple):
    id: int
