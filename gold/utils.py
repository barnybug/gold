import hashlib
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Optional

from textual.validation import ValidationResult, Validator

from . import db, models


QUIET_LOGGERS = ("httpx", "httpcore", "asyncio")


def configure_logging(level: int, handlers: list[logging.Handler], format: str = "%(message)s"):
    logging.basicConfig(level=level, datefmt="[%X]", format=format, handlers=handlers)
    logging.root.setLevel(level)
    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)


def utcnow():
    return datetime.utcnow().replace(tzinfo=UTC)


def sum_cost_amount(postings: list[models.Posting]):
    return sum((p.cost_amount for p in postings), Decimal())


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


def round_money(amount: Decimal, currency: str) -> Decimal:
    """Round to the penny, unless it's a quantity of something else, such as shares."""
    if currency in CURRENCIES:
        return amount.quantize(Decimal("0.01"))
    return amount


def format_amount(amount: Decimal, currency: str):
    if symbol := CURRENCIES.get(currency):
        sign = "-" if amount.is_signed() else ""
        n = format(abs(amount), ".2f")
        return f"{sign}{symbol}{n}"
    return f"{amount:f} {currency}"  # not in scientific notation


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
        if b == 0:
            return Position(self)
        ret = Position(self)
        ret += b
        return ret

    def __radd__(self, b) -> "Position":
        # Provided for sum to work
        return self.__add__(b)

    def __sub__(self, b: "Position") -> "Position":
        ret = Position(self)
        ret -= b
        return ret

    def __str__(self) -> str:
        return " ".join(format_amount(key, value) for key, value in self.items())

    @property
    def partition(self):
        currencies = [key for key in self.keys() if len(key) == 3]
        others = [key for key in self.keys() if len(key) != 3]
        return currencies, others


FORMATS = [
    "%Y-%m-%dT%H:%M:%S.%f%z",
    "%Y-%m-%dT%H:%M:%S%z",
    "%Y-%m-%d %H:%M:%S%z",
    "%Y-%m-%d %H:%M:%S.%f",
    "%Y-%m-%dT%H:%M:%S.%f",
    "%Y-%m-%dT%H:%M",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d",
    "%Y%m%d",
    "%d/%m/%Y",
    "%d %b %Y",
]


def parse_timestamp(s: str, normalize: bool = True) -> datetime:
    for format in FORMATS:
        try:
            ret = datetime.strptime(s, format)
            if not normalize:
                return ret
            if ret.tzinfo is not None:
                ret = ret.astimezone(UTC)
            return ret.replace(tzinfo=None, microsecond=0)
        except ValueError:
            pass

    # fixup
    if m := re.fullmatch(r"(.+)\.(\d{6})\d+Z$", s):
        return parse_timestamp(m.expand(r"\1.\2Z"))

    raise ValueError(f"Unparseable timestamp: {s!r}")


class TimestampValidator(Validator):
    def __init__(self, allow_empty: bool) -> None:
        self.allow_empty = allow_empty
        super().__init__()

    def validate(self, value: str) -> ValidationResult:
        if self.allow_empty and value == "":
            return self.success()
        try:
            parse_timestamp(value)
            return self.success()
        except ValueError:
            return self.failure()


def format_timestamp(d: datetime | None) -> str:
    if d is None:
        return ""
    if d.hour == 0 and d.minute == 0 and d.second == 0:
        return d.astimezone(None).strftime("%Y-%m-%d")
    return d.astimezone(None).strftime("%Y-%m-%d %H:%M:%S")


def validate_currency(currency: str):
    if not re.match(r"[A-Z][A-Z0-9]{2,}$", currency):
        raise ValueError("invalid currency")


class CurrencyValidator(Validator):
    def validate(self, value: str) -> ValidationResult:
        if re.match(r"[A-Z][A-Z0-9]{1,}$", value):
            return self.success()
        return self.failure("Invalid currency")


@dataclass
class ImportStats:
    records: int = 0
    created: int = 0
    earliest: datetime | None = None
    latest: datetime | None = None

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


def assertion_due(tx: db.Transaction, account_name: str, now: datetime, currency: str | None = None) -> bool:
    account = tx.query(models.Account).lookup(name=account_name)
    q = tx.query(models.Assertion).filter_by(account_id=account.id).order_by("timestamp DESC")
    if currency:
        q = q.filter_by(currency=currency)
    last_assertion = q.first()
    before = now - timedelta(days=30)
    return last_assertion is None or last_assertion.timestamp < before


# Fidelity, InvestEngine don't provide symbols in transactions.
NAME_TO_SYMBOL = {
    "Fidelity Cash Fund W - ACC": "BD1RHT8",
    "HSBC FTSE All World Index Fund C Acc": "BMJJJF9",
    "SPDR Bloomberg Barclays 15+ Year Gilt": "GLTL",
    "Xtrackers GBP Overnight Rate Swap": "XSTR",
    "iShares UK Gilts 0-5yr": "IGL5",
}
