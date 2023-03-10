from dataclasses import dataclass
import re
from typing import Optional
import tomllib

@dataclass
class Importer:
    match: re.Pattern
    format: str
    date: str
    description: str
    amount: str
    payee: Optional[str] = None
    currency: Optional[str] = None
    dayfirst: bool = False

    def __post_init__(self):
        r = re.escape(self.match).replace("\*", ".+")
        self.match = re.compile(r)


@dataclass
class Config:
    documents: str = "documents"
    importers: list[Importer] = None
    default_currency: str = "GBP"

    def __post_init__(self):
        self.importers = [Importer(**p) for p in self.importers]

def load():
    with open("gold.toml", "rb") as f:
        return Config(**tomllib.load(f))
