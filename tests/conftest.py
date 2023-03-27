import pytest

from gold import data
from gold import db


@pytest.fixture
def tmp_db(tmp_path):
    conn = db.connect(tmp_path)
    with conn.begin() as tx:
        db.create_schema(tx)
    return conn


@pytest.fixture
def tmp_journal(tmp_path):
    return data.Journal(tmp_path)
