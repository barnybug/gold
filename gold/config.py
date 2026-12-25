import tomllib
from dataclasses import field
from pathlib import Path
from typing import Any

from pydantic import ConfigDict, ValidationError, field_validator
from pydantic.dataclasses import dataclass as pydantic_dataclass

# Reject unknown keys, to catch typos
dataclass = pydantic_dataclass(config=ConfigDict(extra="forbid"))


class ConfigError(Exception):
    pass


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
    accounts: dict[str, str] | None = None
    archive: bool = False
    manual: bool = False
    csv: CSV | None = None
    api_key: str | None = None

    @field_validator("csv", mode="before")
    @classmethod
    def _empty_csv(cls, value: Any):
        return value or None  # an empty table uses the importer's defaults


@dataclass
class Balance:
    plugins: list[str] = field(default_factory=list)


@dataclass
class Credentials:
    plugin: str = "bitwarden"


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
    truelayer: Truelayer | None = None
    documents: Path = Path("documents")
    data: Path = Path("data")
    default_currency: str = "GBP"
    balance: Balance = field(default_factory=Balance)
    credentials: Credentials = field(default_factory=Credentials)
    rules: list[Rule] = field(default_factory=list)

    @field_validator("documents", "data")
    @classmethod
    def _expanduser(cls, value: Path):
        return value.expanduser()

    @field_validator("rules", mode="before")
    @classmethod
    def _named_rules(cls, value: Any):
        # [rules.<name>] tables
        if isinstance(value, dict):
            return [{"name": name, "config": config} for name, config in value.items()]
        return value


DEFAULT_PATH = Path("~/.config/gold/gold.toml")


def load(path: Path = DEFAULT_PATH) -> Config:
    path = path.expanduser()
    try:
        with path.open("rb") as f:
            return Config(**tomllib.load(f))
    except OSError as ex:
        raise ConfigError(f"Unable to read config {path}: {ex.strerror}") from ex
    except tomllib.TOMLDecodeError as ex:
        raise ConfigError(f"Invalid TOML in {path}: {ex}") from ex
    except ValidationError as ex:
        # Leave out the input values, and the original exception that has them, as they may be secrets
        errors = [f"  {'.'.join(map(str, e['loc']))}: {_message(e)}" for e in ex.errors()]
        message = "\n".join([f"Invalid config {path}:", *errors])
    raise ConfigError(message)


def _message(error: dict) -> str:
    if error["type"] == "unexpected_keyword_argument":
        return "unknown setting"
    if error["type"] in ("missing", "missing_argument"):
        return "required setting is missing"
    return error["msg"]
