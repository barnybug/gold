from decimal import Decimal
from functools import cache
from pathlib import Path
import sqlite3


class Connection:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def begin(self):
        return Transaction(self.conn.cursor())


class Query:
    def __init__(self, cls, tx, terms, order=None):
        self.cls = cls
        self.tx = tx
        self.terms = terms
        self.order = order

    def __iter__(self):
        table = self.cls.__name__.lower() + "s"
        where = " AND ".join(term[0] for term in self.terms)
        values = [term[1] for term in self.terms]
        columns = self.cls._fields
        sql = f"SELECT {','.join(columns)} FROM {table} WHERE {where}"
        if self.order:
            sql += f" ORDER BY {self.order}"
        self.tx.cu.execute(sql, values)
        for row in self.tx.cu:
            yield self.cls(*row)

    def one(self, **kwargs):
        for row in self.filter_by(**kwargs):
            return row
        return None

    def filter(self, *terms):
        return Query(self.cls, self.tx, self.terms + list(terms))

    def filter_by(self, **kwargs):
        terms = [eq(field, kwargs[field]) for field in kwargs]
        return self.filter(*terms)
    
    def order_by(self, order):
        return Query(self.cls, self.tx, self.terms, order)
        
    @cache
    def lookup(self, **kwargs):
        if result := self.one(**kwargs):
            return result
        
        self.tx.insert(self.cls(id=None, **kwargs))
        return self.cls(id=self.tx.lastrowid, **kwargs)
    
def eq(a, b):
    if b is None:
        return (f"{a} IS ?", b)
    return (f"{a} = ?", b)


def ne(a, b):
    if b is None:
        return (f"{a} IS NOT ?", b)
    return (f"{a} != ?", b)


class Transaction:
    def __init__(self, cu: sqlite3.Cursor):
        self.cu = cu

    def execute(self, sql, params={}):
        self.cu.execute(sql, params)

    def query(self, cls):
        return Query(cls, self, [])

    def insert(self, obj):
        self.bulk_insert([obj])
        self.cu.execute("SELECT last_insert_rowid()")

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
    account_id INTEGER NOT NULL,
    transaction_id INTEGER,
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
