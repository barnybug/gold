import logging
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timezone
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Generic, NamedTuple, TypeVar


class Connection:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def begin(self):
        return Transaction(self.conn.cursor())

    @property
    def total_changes(self):
        return self.conn.total_changes


class MissingRecord(Exception):
    pass


class DBError(Exception):
    pass


class DuplicateKeyError(DBError):
    pass


class SchemaVersionError(DBError):
    pass


# Increase when existing databases must be rebuilt from the journal:
# 1: amounts are stored to 8 decimal places, rather than 2
SCHEMA_VERSION = 1


def eq(column: str, value):
    if value is None:
        return (f"{column} IS ?", [value])
    return (f"{column} = ?", [value])


def ne(column: str, value):
    if value is None:
        return (f"{column} IS NOT ?", [value])
    return (f"{column} != ?", [value])


def like(column: str, value):
    return (f"{column} LIKE ?", [value])


def gt(column, a):
    return (f"{column} > ?", [a])


def lt(column, a):
    return (f"{column} < ?", [a])


def between(column, a, b):
    return (f"{column} BETWEEN ? AND ?", [a, b])


def placeholders(items):
    return ",".join("?" for _ in items)


def in_(column: str, values):
    return (f"{column} IN ({placeholders(values)})", values)


def or_(*args):
    sql = " OR ".join(a for a, _ in args)
    sql = f"({sql})"
    values = [i for _, v in args for i in v]
    return (sql, values)


def and_(*args):
    sql = " AND ".join(a for a, _ in args)
    sql = f"({sql})"
    values = [i for _, v in args for i in v]
    return (sql, values)


T = TypeVar("T", bound=NamedTuple)


@dataclass
class Query(Generic[T]):
    cls: type[T]
    tx: "Transaction"
    terms: list = field(default_factory=list)
    order: str | None = None
    group: str | None = None
    limits: str | None = None
    havings: str | None = None

    def __str__(self) -> str:
        return repr(self._query())

    def _query(self, columns=None) -> tuple[str, list]:
        table = self.cls.__name__.lower() + "s"
        if columns is None:
            columns = self.cls._fields
        sql = f"SELECT {','.join(columns)} FROM {table}"  # noqa: S608
        if self.terms:
            where, values = and_(*self.terms)
            sql += f" WHERE {where}"
        else:
            values = []
        if self.group:
            sql += f" GROUP BY {self.group}"
        if self.havings:
            sql += f" HAVING {self.havings}"
        if self.order:
            sql += f" ORDER BY {self.order}"
        if self.limits:
            sql += f" LIMIT {self.limits}"
        return sql, values

    def count(self) -> int:
        sql, values = self._query(["COUNT(1)"])
        self.tx.cu.execute(sql, values)
        (count,) = self.tx.cu.fetchone()
        return count

    def __iter__(self) -> Iterator[T]:
        sql, values = self._query()
        self.tx.cu.execute(sql, values)
        for row in self.tx.cu:
            yield self.cls(*row)

    def one(self, **kwargs) -> T:
        if result := self.first(**kwargs):
            return result
        raise MissingRecord(f"No {self.cls.__name__} record for {kwargs!r}")

    def first(self, **kwargs) -> T | None:
        for row in self.filter_by(**kwargs):
            return row
        return None

    def filter(self, *terms) -> "Query[T]":
        return replace(self, terms=self.terms + list(terms))

    def filter_by(self, **kwargs) -> "Query[T]":
        terms = [eq(field, kwargs[field]) for field in kwargs]
        return self.filter(*terms)

    def limit(self, limit) -> "Query[T]":
        return replace(self, limits=limit)

    def order_by(self, order) -> "Query[T]":
        return replace(self, order=order)

    def group_by(self, group) -> "Query[T]":
        return replace(self, group=group)

    def having(self, having) -> "Query[T]":
        return replace(self, havings=having)

    def lookup(self, **kwargs) -> T:
        """Find the matching record, creating it if missing.

        Not cached: a cached record could be from another database, or have been rolled back.
        """
        if result := self.first(**kwargs):
            return result

        return self.tx.insert(self.cls(id=None, **kwargs))


@cache
def _insert_sql(cls, or_ignore=False):
    table = cls.__name__.lower() + "s"
    columns = cls._fields
    or_ignore = "OR IGNORE" if or_ignore else ""
    sql = f"INSERT {or_ignore} INTO {table} ({','.join(columns)}) VALUES ({placeholders(columns)})"  # noqa: S608
    return sql


@cache
def _delete_sql(cls):
    table = cls.__name__.lower() + "s"
    sql = f"DELETE FROM {table} WHERE id=?"  # noqa: S608
    return sql


@cache
def _update_sql(cls, columns):
    table = cls.__name__.lower() + "s"
    sets = ",".join(f"{c}=?" for c in columns)
    sql = f"UPDATE {table} SET {sets} WHERE id=?"  # noqa: S608
    return sql


class Transaction:
    def __init__(self, cu: sqlite3.Cursor):
        self.cu = cu

    def execute(self, sql: str, params: list | tuple = ()):
        self.cu.execute(sql, params)

    def __iter__(self):
        return iter(self.cu)

    def fetchone(self):
        return self.cu.fetchone()

    def fetchall(self):
        return self.cu.fetchall()

    def fetchmany(self, size: int | None = 1):
        return self.cu.fetchmany(size)

    def query(self, cls: type[T]) -> Query[T]:
        return Query(cls, self, [])

    def insert(self, obj, or_ignore=False):
        try:
            self.bulk_insert([obj], or_ignore)
        except sqlite3.IntegrityError as ex:
            raise DuplicateKeyError(*ex.args) from ex
        (rowid,) = self.cu.execute("SELECT last_insert_rowid()").fetchone()
        return obj._replace(id=rowid)

    def delete(self, obj):
        sql = _delete_sql(type(obj))
        self.cu.execute(sql, [obj.id])
        return self.cu.rowcount

    def bulk_insert(self, objects, or_ignore=True):
        if len(objects) == 0:
            return
        cls = type(objects[0])
        sql = _insert_sql(cls, or_ignore=or_ignore)
        try:
            parameters = [obj for obj in objects]
            self.cu.executemany(sql, parameters)
        except sqlite3.IntegrityError as ex:
            raise DBError(sql, f"{len(parameters)} placeholders", *ex.args) from ex

    def update(self, obj, fields=None):
        cls = type(obj)
        if fields is None:
            fields = cls._fields[1:]
        sql = _update_sql(cls, tuple(fields))
        values = [getattr(obj, field) for field in fields] + [obj.id]
        try:
            self.cu.execute(sql, values)
        except sqlite3.IntegrityError as ex:
            logging.getLogger("db").exception("Update failed %s:\n%s\nwith %r", ex, sql, values)
            raise
        return self.cu.rowcount

    def drop_table(self, name: str):
        self.execute(f"DROP TABLE IF EXISTS {name}")

    @property
    def lastrowid(self):
        return self.cu.lastrowid

    @property
    def rowcount(self):
        return self.cu.rowcount

    def commit(self):
        self.cu.connection.commit()

    def rollback(self):
        self.cu.connection.rollback()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, exc_traceback):
        if exc_type is None:
            self.commit()
        else:
            # Never leave uncommitted changes on the connection: it is shared, so
            # they would be committed by the next unrelated commit.
            self.rollback()


# Amounts are stored as integers, scaled to 8 decimal places. That is enough for fractional shares,
# and leaves room in 64 bits for totals of up to 92 billion.
DECIMAL_PLACES = 8


def adapt_decimal(val: Decimal) -> int:
    """Convert from Decimal to scaled integer for DB"""
    ret = int(val.scaleb(DECIMAL_PLACES).quantize(0))
    if abs(ret) >= 2**63:
        raise OverflowError(f"{val} is too large to store")
    return ret


sqlite3.register_adapter(Decimal, adapt_decimal)


def convert_decimal(val: bytes) -> Decimal:
    """Convert from scaled integer in DB to Decimal, with no more decimal places than needed, but at least 2."""
    hundredths, remainder = divmod(int(val), 10 ** (DECIMAL_PLACES - 2))
    if remainder == 0:
        # scaleb maintains sigfigs 200->2.00
        return Decimal(hundredths).scaleb(-2)
    return Decimal(int(val)).scaleb(-DECIMAL_PLACES).normalize()


sqlite3.register_converter("decimalint", convert_decimal)


def adapt_datetime(val: datetime):
    if val.tzinfo:  # convert to UTC for storage
        val = val.astimezone(UTC).replace(tzinfo=None)
    return val.isoformat(" ")


sqlite3.register_adapter(datetime, adapt_datetime)


def convert_timestamp(val: bytes):
    """Convert from db to datetime object."""
    datepart, timepart = val.split(b" ")
    year, month, day = map(int, datepart.split(b"-"))
    timepart_full = timepart.split(b".")
    hours, minutes, seconds = map(int, timepart_full[0].split(b":"))
    if len(timepart_full) == 2:
        fraction = timepart_full[1].decode()
        microseconds = int(f"{fraction:0<6.6}")
    else:
        microseconds = 0

    val = datetime(year, month, day, hours, minutes, seconds, microseconds)
    return val.replace(tzinfo=UTC)


sqlite3.register_converter("timestamp", convert_timestamp)


def clear(path: Path):
    (path / "gold.db").unlink(missing_ok=True)


def connect(path: Path) -> Connection:
    path.mkdir(parents=True, exist_ok=True)
    db_path = path / "gold.db"
    # Several processes may share the database (e.g. a `gold web` session per browser tab),
    # so wait for another's write lock rather than failing with "database is locked".
    conn = sqlite3.connect(
        db_path,
        timeout=30,
        detect_types=sqlite3.PARSE_DECLTYPES | sqlite3.PARSE_COLNAMES,
    )
    check_schema_version(conn, db_path)
    return Connection(conn)


def check_schema_version(conn: sqlite3.Connection, db_path: Path):
    (tables,) = conn.execute("SELECT COUNT(1) FROM sqlite_master WHERE type='table'").fetchone()
    (version,) = conn.execute("PRAGMA user_version").fetchone()
    if tables and version != SCHEMA_VERSION:
        conn.close()
        raise SchemaVersionError(
            f"{db_path} is schema version {version}, but this version of gold needs {SCHEMA_VERSION}. "
            "Run `gold journal rebuild` to rebuild it from the journal."
        )


def create_schema(tx: Transaction):
    tx.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    tx.cu.executescript(
        """
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY,
    name TEXT,
    opened timestamp NULL,
    closed timestamp NULL,
    external BOOLEAN
);
CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY
);
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY,
    filename TEXT NOT NULL,
    sha256 TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS postings (
    id INTEGER PRIMARY KEY,
    timestamp timestamp NOT NULL,
    key TEXT NOT NULL,
    account_id INTEGER NOT NULL,
    transaction_id INTEGER,
    payee TEXT,
    description TEXT,
    amount DECIMALINT NOT NULL,
    currency TEXT NOT NULL,
    cost_amount DECIMALINT NOT NULL,
    cost_currency TEXT NOT NULL,
    source_id INTEGER NULL,
    pending BOOLEAN
);
CREATE TABLE IF NOT EXISTS assertions (
    id INTEGER PRIMARY KEY,
    timestamp timestamp NOT NULL,
    account_id INTEGER NOT NULL,
    amount DECIMALINT NOT NULL,
    currency TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS accounts_name ON accounts (name);
CREATE UNIQUE INDEX IF NOT EXISTS postings_key ON postings (key);
CREATE INDEX IF NOT EXISTS postings_transaction_id ON postings (transaction_id);
CREATE VIEW IF NOT EXISTS pa AS
  SELECT p.id, p.timestamp, p.payee, p.description, p.amount, p.currency, p.cost_amount, p.cost_currency,
  p.transaction_id, a.name as account_name
    FROM postings p
    JOIN accounts a
  ON p.account_id=a.id;
"""
    )
