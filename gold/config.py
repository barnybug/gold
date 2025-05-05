import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class CSV:
    date: str | None = None
    description: str | None = None
    account: str | None = None
    amount: str | None = None
    currency: str | None = None
    cost_amount: str | None = None
    cost_currency: str | None = None
    debit: str | None = None
    payee: str | None = None
    transaction: str | None = None
    balance: str | None = None
    dayfirst: bool = False
    key: str | None = None
    negate: bool = False
    skiprows: int = 0


@dataclass
class Importer:
    module: str
    source: str
    account: str | None = None
    accounts: dict | None = None
    archive: bool = False
    manual: bool = False
    csv: CSV | None = None
    api_key: str | None = None

    def __post_init__(self):
        self.csv = CSV(**self.csv) if self.csv else None


@dataclass
class Balance:
    plugins: list[str]


@dataclass
class Rule:
    name: str
    config: dict


@dataclass
class Truelayer:
    client_id: str
    client_secret: str


@dataclass
class Config:
    importers: list[Importer]
    truelayer: Truelayer | None
    documents: Path = "documents"
    data: Path = "data"
    default_currency: str = "GBP"
    balance: Balance = None
    rules: list[Rule] = None

    def __post_init__(self):
        self.balance = Balance(**self.balance) if self.balance else Balance([])
        self.data = Path(self.data).expanduser()
        self.documents = Path(self.documents).expanduser()
        self.importers = [Importer(**p) for p in self.importers]
        self.truelayer = Truelayer(**self.truelayer) if self.truelayer else None
        self.rules = [Rule(name, cfg) for name, cfg in self.rules.items()] if self.rules else None


def load():
    path = Path("~/.config/gold/gold.toml").expanduser()
    with path.open("rb") as f:
        return Config(**tomllib.load(f))
