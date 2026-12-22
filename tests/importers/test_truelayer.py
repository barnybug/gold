import asyncio
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest

from gold import checks, config, data, models, utils
from gold.importers.truelayer import Importer, make_transaction

from helpers import sample_posting


def test_monzo():
    row = {
        "timestamp": "2023-04-07T08:37:08.845Z",
        "description": "Bob Dole",
        "transaction_type": "DEBIT",
        "transaction_category": "TRANSFER",
        "transaction_classification": [],
        "amount": -100.0,
        "currency": "GBP",
        "transaction_id": "82a21a34b89969dd3cb01afe8c4cca81",
        "provider_transaction_id": "tx_0000AUP3t1YJAISi4WiPtj",
        "normalised_provider_transaction_id": "txn-70caa6589faf6412e",
        "meta": {
            "provider_category": "payport_faster_payments",
            "transaction_type": "Debit",
            "provider_id": "tx_0000AUP3t1YJAISi4WiPtj",
            "counter_party_preferred_name": "Bob Dole",
        },
    }
    t = make_transaction(row)
    assert t.timestamp == datetime(2023, 4, 7, 8, 37, 8)
    assert t.description == "Bob Dole"
    assert t.payee == "Bob Dole"
    assert t.amount == Decimal("-100")


def test_monzo2():
    row = {
        "timestamp": "2023-04-11T02:01:23.962Z",
        "description": "South Exampletonshire District Council",
        "transaction_type": "DEBIT",
        "transaction_category": "DIRECT_DEBIT",
        "transaction_classification": [],
        "amount": -150.00,
        "currency": "GBP",
        "transaction_id": "d5899750b578f30ac29e753f1b9481d7",
        "provider_transaction_id": "tx_0000AUWmcf3atGRBYlJVXl",
        "normalised_provider_transaction_id": "txn-c4276231c435a7145",
        "meta": {
            "provider_category": "bacs",
            "transaction_type": "Debit",
            "provider_id": "tx_0000AUWmcf3atGRBYlJVXl",
            "counter_party_preferred_name": "South Exampletonsh",
        },
    }
    t = make_transaction(row)
    assert t.description == "South Exampletonshire District Council"
    assert t.payee == "South Exampletonsh"


def test_firstdirect():
    row = {
        "timestamp": "2023-03-24T00:00:00Z",
        "description": "COLLEGE OF EXAMPLEEXAMPLETON",
        "transaction_type": "DEBIT",
        "transaction_category": "PURCHASE",
        "transaction_classification": ["Education"],
        "merchant_name": "College of Exampleton",
        "amount": -2.4,
        "currency": "GBP",
        "transaction_id": "2996c8737758a3f58275ef84e4109843",
        "provider_transaction_id": "2432023083175126760080000-0521M10000000000002400000000000002400000000000)))",
        "normalised_provider_transaction_id": "txn-419514f3d2b4004c4",
        "running_balance": {"currency": "GBP", "amount": 123.45},
        "meta": {
            "provider_reference": "COLLEGE OF EXAMPLEEXAMPLETON",
            "provider_category": ")))",
            "transaction_type": "Debit",
            "provider_id": "2432023083175126760080000-0521M10000000000002400000000000002400000000000)))",
        },
    }
    t = make_transaction(row)
    assert t.description == "EXAMPLETON"
    assert t.payee == "College of Exampleton"
    assert t.amount == Decimal("-2.40")
    assert t.running_balance == Decimal("123.45")
    assert t.running_currency == "GBP"


def test_firstdirect2():
    row = {
        "timestamp": "2023-04-07T00:00:00Z",
        "description": "Joint account Bills",
        "transaction_type": "DEBIT",
        "transaction_category": "BILL_PAYMENT",
        "transaction_classification": [],
        "amount": -50.0,
        "currency": "GBP",
        "transaction_id": "9b15af04e2b0ebac419ecc32bac704ea",
        "provider_transaction_id": "0732023097093603059240000-0223P10000000008000000000000008000000000000000BP",
        "normalised_provider_transaction_id": "txn-5e7a17f2e0a949417",
        "running_balance": {"currency": "GBP", "amount": 10.00},
        "meta": {
            "provider_reference": "Joint account     Bills",
            "provider_category": "BP",
            "transaction_type": "Debit",
            "provider_id": "0732023097093603059240000-0223P10000000008000000000000008000000000000000BP",
        },
    }
    t = make_transaction(row)
    assert t.description == "Bills"
    assert t.payee == "Joint account"
    assert t.amount == Decimal("-50.00")


def test_amex():
    row = {
        "timestamp": "2023-04-06T00:00:00Z",
        "description": "CO-OP COMMERCIAL ROAD LONDON",
        "transaction_type": "DEBIT",
        "transaction_category": "DEBIT",
        "transaction_classification": ["Shopping", "Groceries"],
        "merchant_name": "Co-op",
        "amount": 2.4,
        "currency": "GBP",
        "transaction_id": "61b7d4c14dab6f9ef6aff015efcc9ac2",
        "meta": {
            "provider_merchant_name": "CO-OP FOOD - COMMERCIAL ROAD",
            "transaction_type": "DEBIT",
            "provider_reference": "AT230970049000011785607",
        },
    }
    t = make_transaction(row)
    assert t.description == "CO-OP COMMERCIAL ROAD LONDON"
    assert t.payee == "Co-op"
    assert t.amount == Decimal("-2.40")


def test_amex2():
    row = {
        "timestamp": "2023-03-19T00:00:00Z",
        "description": "SAINSBURY'S EXAMPLETON",
        "transaction_type": "DEBIT",
        "transaction_category": "DEBIT",
        "transaction_classification": ["Shopping"],
        "merchant_name": "Sainsbury's",
        "amount": 6.9,
        "currency": "GBP",
        "transaction_id": "6398d7d27c7175b2c40f437daa492166",
        "meta": {
            "provider_merchant_name": "SAINSBURYS",
            "transaction_type": "DEBIT",
            "provider_reference": "AT230790034000011842302",
        },
    }
    t = make_transaction(row)
    assert t.description == "SAINSBURY'S EXAMPLETON"
    assert t.payee == "Sainsbury's"


def test_amex3():
    row = {
        "timestamp": "2023-03-24T00:00:00Z",
        "description": "ALDI EXAMPLETON 123456 EXAMPLETON",
        "transaction_type": "DEBIT",
        "transaction_category": "DEBIT",
        "transaction_classification": ["Shopping", "Groceries"],
        "merchant_name": "Aldi",
        "amount": 19.6,
        "currency": "GBP",
        "transaction_id": "6ce6ef83fc063c51fd7e3d371ecb824d",
        "meta": {
            "provider_merchant_name": "ALDI",
            "transaction_type": "DEBIT",
            "provider_reference": "AT230840033000011851091",
        },
    }
    t = make_transaction(row)
    assert t.description == "ALDI EXAMPLETON 123456 EXAMPLETON"
    assert t.payee == "Aldi"


def test_amex4():
    row = {
        "timestamp": "2023-04-10T00:00:00Z",
        "description": "AMAZON.CO.UK*CN3SU3JD5 AMAZON.CO.UK",
        "transaction_type": "DEBIT",
        "transaction_category": "DEBIT",
        "transaction_classification": ["Shopping"],
        "merchant_name": "Amazon",
        "amount": 2.0,
        "currency": "GBP",
        "transaction_id": "1ddc273eb5b2791b5a60307b1075184d",
        "meta": {
            "provider_merchant_name": "AMAZON CO UK RETAIL",
            "transaction_type": "DEBIT",
            "provider_reference": "AT231010066000010286411",
        },
    }
    t = make_transaction(row)
    assert t.description == "AMAZON.CO.UK*CN3SU3JD5 AMAZON.CO.UK"
    assert t.payee == "Amazon"




@pytest.fixture
def importer(tmp_path):
    cfg = config.Config(importers=[], truelayer={"client_id": "", "client_secret": ""}, data=tmp_path)
    return Importer(cfg, config.Importer(module="truelayer", source="key"))


def test_dedup_empty(importer):
    new_transactions, confirmations, rescinded = importer._deduplicate_logic([], [], [])
    assert not new_transactions
    assert not confirmations
    assert not rescinded


def sample_transaction(**kwargs):
    row = {
        "timestamp": "2023-04-07T08:37:08.845Z",
        "description": "Bob Dole",
        "transaction_type": "DEBIT",
        "transaction_category": "TRANSFER",
        "transaction_classification": [],
        "amount": -100.0,
        "currency": "GBP",
        "transaction_id": "82a21a34b89969dd3cb01afe8c4cca81",
        "provider_transaction_id": "tx_0",
        "meta": {},
    } | kwargs
    return make_transaction(row)


def to_posting(importer, transaction):
    return importer.transaction_to_posting(transaction)


def test_dedup_simple(importer):
    t1 = to_posting(importer, sample_transaction(provider_transaction_id="tx_0"))
    t2 = to_posting(importer, sample_transaction(provider_transaction_id="tx_1"))
    new_transactions, confirmations, rescinded = importer._deduplicate_logic([t1], [t2], [])
    assert new_transactions == [t1, t2]
    assert not confirmations
    assert not rescinded


def test_dedup_rescinded(importer):
    m1 = sample_posting(1)
    new_transactions, confirmations, rescinded = importer._deduplicate_logic([], [], [m1])
    assert not new_transactions
    assert not confirmations
    assert rescinded == [m1]


def test_dedup_confirmed(importer):
    t1 = to_posting(importer, sample_transaction(provider_transaction_id="tx_0"))
    m1 = sample_posting(1, key=data.hash_key("tx_0"))
    new_transactions, confirmations, rescinded = importer._deduplicate_logic([], [t1], [m1])
    assert not new_transactions
    assert len(confirmations) == 1
    assert not rescinded


def test_dedup_confirmed_loose(importer):
    # Amex and others don't maintain a consistent identifier, so need to match on date+amount.
    t1 = to_posting(importer, sample_transaction(provider_transaction_id="tx_0"))
    m1 = sample_posting(1, timestamp=datetime(2023, 4, 7, 8, 37, 8), amount=Decimal("-100.00"))
    new_transactions, confirmations, rescinded = importer._deduplicate_logic([], [t1], [m1])
    assert not new_transactions
    assert len(confirmations) == 1
    assert not rescinded


def test_dedup_confirmed_loose_5d(importer):
    # TSB the transaction date of pending can shift forward by 5 days when confirmed, so
    # allow up to 5 days for confirmation (3 days + 2 weekend).
    t1 = to_posting(importer, sample_transaction(provider_transaction_id="tx_0"))
    m1 = sample_posting(1, timestamp=datetime(2023, 4, 2, 0, 0), amount=Decimal("-100.00"))
    new_transactions, confirmations, rescinded = importer._deduplicate_logic([], [t1], [m1])
    assert not new_transactions
    assert len(confirmations) == 1
    assert not rescinded


def test_dedup_confirmed_loose_back_1d(importer):
    # Amex the transaction date of pending can shift backward when confirmed (!)
    t1 = to_posting(importer, sample_transaction(provider_transaction_id="tx_0"))
    m1 = sample_posting(1, timestamp=datetime(2023, 4, 8, 0, 0, 0), amount=Decimal("-100.00"))
    new_transactions, confirmations, rescinded = importer._deduplicate_logic([], [t1], [m1])
    assert not new_transactions
    assert len(confirmations) == 1
    assert not rescinded


def exchange_row(amount: float, currency: str) -> dict:
    return {
        "timestamp": "2023-04-07T08:37:08.845Z",
        "description": "Exchange",
        "transaction_type": "CREDIT" if amount > 0 else "DEBIT",
        "transaction_category": "TRANSFER",
        "transaction_classification": [],
        "amount": amount,
        "currency": currency,
        "transaction_id": currency,
        "provider_transaction_id": "tx_0",
        "meta": {"provider_category": "EXCHANGE"},
    }


def run_exchange(importer, tmp_db, monkeypatch, rows: dict[str, dict]) -> list[models.Posting]:
    """Run an import with a transaction for each account name"""

    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def get(self, url, **kwargs):
            name = url.split("/")[-2]
            return httpx.Response(200, json={"results": [] if url.endswith("/pending") else [rows[name]]})

    async def token():
        return "token"

    monkeypatch.setattr(httpx, "AsyncClient", Client)
    monkeypatch.setattr(importer.oauth_manager, "get_access_token", token)
    monkeypatch.setattr(utils, "assertion_due", lambda *args: False)
    monkeypatch.setattr(importer, "_time_range_params", lambda account: {})
    importer.icfg.accounts = {name: f"Assets:{name}" for name in rows}
    importer.state["accounts"] = {name: {"name": name, "liability": False, "from": 0} for name in rows}
    with tmp_db.begin() as tx:
        asyncio.run(importer._run(tx, force=False))
        assert checks.integrity(tx)
        return list(tx.query(models.Posting).order_by("currency"))


@pytest.mark.parametrize("order", [("GBP", "EUR"), ("EUR", "GBP")])
def test_exchange_paired(importer, tmp_db, monkeypatch, order):
    rows = {"GBP": exchange_row(-100.0, "GBP"), "EUR": exchange_row(115.0, "EUR")}
    eur, gbp = run_exchange(importer, tmp_db, monkeypatch, {name: rows[name] for name in order})
    assert eur.transaction_id is not None
    assert eur.transaction_id == gbp.transaction_id
    assert (eur.amount, eur.cost_amount, eur.cost_currency) == (Decimal("115"), Decimal("100"), "GBP")
    assert (gbp.amount, gbp.cost_amount, gbp.cost_currency) == (Decimal("-100"), Decimal("-100"), "GBP")


def test_exchange_single_side_left_unpaired(importer, tmp_db, monkeypatch):
    (gbp,) = run_exchange(importer, tmp_db, monkeypatch, {"GBP": exchange_row(-100.0, "GBP")})
    assert gbp.transaction_id is None


@pytest.mark.parametrize("hours, due", [(7.9, False), (8.1, True)])
def test_refresh_due(importer, monkeypatch, hours, due):
    monkeypatch.setenv("TZ", "Asia/Tokyo")
    time.tzset()
    try:
        importer.state["last_refresh"] = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=hours)
        assert importer.refresh_due() is due
    finally:
        monkeypatch.undo()
        time.tzset()
