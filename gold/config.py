from dataclasses import dataclass, field
from pathlib import Path
import tomllib


@dataclass
class Importer:
    module: str
    source: str
    account: str | None = None
    archive: bool = False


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


@dataclass
class Balance:
    plugins: list[str]


class Rule(dict):
    pass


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
    rules: dict[str, dict] = field(default_factory=dict)

    def __post_init__(self):
        self.balance = Balance(**self.balance) if self.balance else Balance([])
        self.data = Path(self.data).expanduser()
        self.documents = Path(self.documents).expanduser()
        self.importers = [Importer(**p) for p in self.importers]
        self.truelayer = Truelayer(**self.truelayer) if self.truelayer else None


def load():
    path = Path("~/.config/gold/gold.toml").expanduser()
    with path.open("rb") as f:
        return Config(**tomllib.load(f))
