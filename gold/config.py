from dataclasses import dataclass
from pathlib import Path
from typing import Optional
import tomllib


@dataclass
class Importer:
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
    balance: Optional[str] = None
    dayfirst: bool = False


@dataclass
class Balance:
    plugins: list[str]


@dataclass
class Extract:
    plugins: list[str]


@dataclass
class Truelayer:
    client_id: str
    client_secret: str
    banks: list[str]


@dataclass
class Config:
    importers: list[Importer]
    truelayer: Truelayer | None
    documents: Path = "documents"
    data: Path = "data"
    default_currency: str = "GBP"
    balance: Balance = None
    extract: Extract = None

    def __post_init__(self):
        self.balance = Balance(**self.balance) if self.balance else Balance([])
        self.extract = Extract(**self.extract) if self.extract else Extract([])
        self.data = Path(self.data).expanduser()
        self.importers = [Importer(**p) for p in self.importers]
        self.truelayer = Truelayer(**self.truelayer) if self.truelayer else None


def load():
    path = Path("~/.config/gold/gold.toml").expanduser()
    with path.open("rb") as f:
        return Config(**tomllib.load(f))
