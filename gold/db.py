from datetime import date
from decimal import Decimal
from functools import cache
from pathlib import Path
import sqlite3
from typing import NamedTuple, Optional


class Connection:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def begin(self):
        return Transaction(self.conn.cursor())


class Query:
    def __init__(self, cls, tx):
        self.cls = cls
        self.tx = tx

    def __iter__(self):
        table = self.cls.__name__.lower() + "s"
        self.tx.cu.execute(f"SELECT * FROM {table}")
        for row in self.tx.cu:
            yield self.cls(*row)
    
    def one(self, **kwargs):
        table = self.cls.__name__.lower() + "s"
        where = " AND ".join(f"{field} = ?" for field in kwargs)
        values = list(kwargs.values())
        row = self.tx.cu.execute(f"SELECT * FROM {table} WHERE {where}", values).fetchone()
        if row is None:
            return None
        return self.cls(*row)
        
    def filter_by(self, **kwargs):
        table = self.cls.__name__.lower() + "s"
        where = " AND ".join(f"{field} = ?" for field in kwargs)
        values = list(kwargs.values())
        self.tx.cu.execute(f"SELECT * FROM {table} WHERE {where}", values)
        for row in self.tx.cu:
            yield self.cls(*row)
        
    @cache
    def lookup(self, **kwargs):
        if result := self.one(**kwargs):
            return result
        
        self.tx.insert(self.cls(id=None, **kwargs))
        return self.cls(id=self.tx.lastrowid, **kwargs)


class Transaction:
    def __init__(self, cu: sqlite3.Cursor):
        self.cu = cu

    def execute(self, sql, params={}):
        self.cu.execute(sql, params)

    def query(self, cls):
        return Query(cls, self)

    def insert(self, obj):
        self.bulk_insert([obj])

    def bulk_insert(self, objects):
        cls = type(objects[0])
        table = cls.__name__.lower() + "s"
        columns = cls._fields[1:]
        sql = f"INSERT INTO {table} ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})"
        self.cu.executemany(sql, [obj[1:] for obj in objects])

    def drop_table(self, name: str):
        self.execute(f"DROP TABLE IF EXISTS {name}")

    @property
    def lastrowid(self):
        return self.cu.lastrowid

    @property
    def rowcount(self):
        return self.cu.rowcount

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, exc_traceback):
        if exc_type is None:
            self.cu.connection.commit()


class Posting(NamedTuple):
    id: Optional[int]
    key: bytes
    account_id: int
    date: date
    payee: Optional[str]
    description: Optional[str]
    amount: Decimal
    currency: str


class Account(NamedTuple):
    id: int
    name: str


def __init__(self, conn: sqlite3.Connection):
    self.conn = conn

def adapt_decimal(val):
    return str(val)

sqlite3.register_adapter(Decimal, adapt_decimal)

def clear():
    Path("gold.db").unlink(missing_ok=True)
    
def connect() -> Connection:
    conn = sqlite3.connect("gold.db")
    return Connection(conn)

def create_schema(tx: Transaction):
    tx.cu.executescript("""
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY,
    name TEXT
);
CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY,
    key,
    payee,
    amount
);
CREATE TABLE IF NOT EXISTS postings (
    id INTEGER PRIMARY KEY,
    key,
    account_id INTEGER,
    date,
    payee TEXT,
    description TEXT,
    amount TEXT NOT NULL,
    currency TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS postings_key ON postings(key);
CREATE TABLE IF NOT EXISTS tx (
    id INTEGER PRIMARY KEY,
    filename TEXT NOT NULL
);
""")
