from dataclasses import dataclass
from pathlib import Path
import re
from typing import Optional
import tomllib


@dataclass
class Importer:
    match: re.Pattern
    date: Optional[str] = None
    description: Optional[str] = None
    account: Optional[str] = None
    amount: Optional[str] = None
    currency: Optional[str] = None
    cost_amount: Optional[str] = None
    cost_currency: Optional[str] = None
    debit: Optional[str] = None
    payee: Optional[str] = None
    transaction: Optional[str] = None
    dayfirst: bool = False

    def __post_init__(self):
        r = re.escape(self.match).replace("\*", ".+")
        self.match = re.compile(r)


@dataclass
class Balance:
    plugins: list[str]


@dataclass
class Truelayer:
    client_id: str
    client_secret: str
    banks: list[str]


@dataclass
class Config:
    balance: Balance
    importers: list[Importer]
    truelayer: Truelayer
    documents: Path = "documents"
    default_currency: str = "GBP"

    def __post_init__(self):
        self.balance = Balance(**self.balance)
        self.documents = Path(self.documents).expanduser()
        self.importers = [Importer(**p) for p in self.importers]
        self.truelayer = Truelayer(**self.truelayer)


def load():
    with open("gold.toml", "rb") as f:
        return Config(**tomllib.load(f))
