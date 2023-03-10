from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import cache
from pathlib import Path
import sqlite3
from typing import NamedTuple, Optional

Cursor = sqlite3.Cursor


def clear():
    Path("gold.db").unlink(missing_ok=True)
    
def connect():
    conn = sqlite3.connect("gold.db")
    cur = conn.cursor()
    cur.executescript("""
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
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY,
    filename TEXT NOT NULL
);
""")
    return conn

class Posting(NamedTuple):
    id: int
    key: str
    account_id: int
    date: date
    payee: Optional[str]
    description: Optional[str]
    amount: Decimal
    currency: str

    @classmethod
    def bulk_insert(cls, cu, postings):
        sql = "INSERT INTO postings (key, account_id, date, payee, description, amount, currency) VALUES (?, ?, ?, ?, ?, ?, ?)"
        cu.executemany(sql, [posting[1:] for posting in postings])


class Account(NamedTuple):
    id: int
    name: str

    @classmethod
    def insert(cls, cu, account):
        sql = "INSERT INTO accounts (name) VALUES (?)"
        cu.execute(sql, account)

    @classmethod
    @cache
    def lookup(cls, cu, name):
        row = cu.execute("SELECT * FROM accounts WHERE name = ?", (name,)).fetchone()
        if row is not None:
            return Account(*row)
        cls.insert(cu, (name,))
        return Account(id=cu.lastrowid, name=name)


def adapt_decimal(val):
    return str(val)

sqlite3.register_adapter(Decimal, adapt_decimal)
