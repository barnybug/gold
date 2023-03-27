from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
import hashlib
from pathlib import Path
import readline
from typing import Optional


def input_with_prefill(prompt, text):
    def hook():
        readline.insert_text(text)
        readline.redisplay()

    readline.set_pre_input_hook(hook)
    result = input(prompt)
    readline.set_pre_input_hook()
    return result


def sha256sum(path: Path):
    with path.open("rb", buffering=0) as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def parse_value(s: str, currency: str):
    if s.startswith("£"):
        currency = "GBP"
        s = s[1:]
    elif s.startswith("$"):
        currency = "USD"
        s = s[1:]
    elif s.startswith("€"):
        currency = "EUR"
        s = s[1:]

    s = s.replace(",", "")
    return Decimal(s), currency


CURRENCIES = {
    "GBP": "£",
    "USD": "$",
    "EUR": "€",
}


def format_amount(amount: Decimal, currency: str):
    if symbol := CURRENCIES.get(currency):
        sign = "-" if amount.is_signed() else ""
        n = format(abs(amount), ".2f")
        return f"{sign}{symbol}{n}"
    return f"{amount} {currency}"


class Position(dict[str, Decimal]):
    """Representation of a collection of currencies/holdings"""

    def __iadd__(self, b: "Position") -> "Position":
        for key, value in b.items():
            if key in self:
                self[key] += value
            else:
                self[key] = value
        return self

    def __isub__(self, b: "Position") -> "Position":
        for key, value in b.items():
            if key in self:
                self[key] -= value
            else:
                self[key] = -value
        return self

    def __add__(self, b: "Position") -> "Position":
        ret = Position(self)
        ret += b
        return ret

    def __sub__(self, b: "Position") -> "Position":
        ret = Position(self)
        ret -= b
        return ret

    @property
    def partition(self):
        currencies = [key for key in self.keys() if len(key) == 3]
        others = [key for key in self.keys() if len(key) != 3]
        return currencies, others


FORMATS = [
    "%Y-%m-%dT%H:%M:%S.%f%z",
    "%Y-%m-%dT%H:%M:%S%z",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d",
    "%Y%m%d",
    "%d/%m/%Y",
]


def parse_timestamp(s: str, normalize: bool = True) -> datetime:
    for format in FORMATS:
        try:
            ret = datetime.strptime(s, format)
            if not normalize:
                return ret
            return ret.astimezone(None).replace(tzinfo=None, microsecond=0)
        except ValueError:
            pass

    raise ValueError("Unparseable timestamp: %r" % s)


@dataclass
class ImportStats:
    records: int = 0
    created: int = 0
    earliest: Optional[datetime] = None
    latest: Optional[datetime] = None

    @staticmethod
    def postings(postings, created: int):
        if not postings:
            return ImportStats()
        earliest = min(p.timestamp for p in postings)
        latest = max(p.timestamp for p in postings)
        return ImportStats(len(postings), created, earliest, latest)

    def __add__(self, b) -> "ImportStats":
        if b.earliest is None or b.latest is None:
            return self
        if self.earliest is None or self.latest is None:
            return b
        return ImportStats(
            self.records + b.records,
            self.created + b.created,
            min(self.earliest, b.earliest),
            max(self.latest, b.latest),
        )

    def __str__(self) -> str:
        if self.records == 0:
            return "0 records"
        return f"{self.created}/{self.records} records ({self.earliest:%Y/%m/%d}-{self.latest:%Y/%m/%d})"
