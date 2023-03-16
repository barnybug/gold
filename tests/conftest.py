import pytest

from gold import db


@pytest.fixture
def tmp_db(tmp_path):
    conn = db.connect(tmp_path)
    with conn.begin() as tx:
        db.create_schema(tx)
    return conn
