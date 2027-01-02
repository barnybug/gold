from decimal import Decimal

from gold import checks, config, data, models
from gold.importers.fidelity import CSVImporter

ACCOUNT = "Assets:Fidelity:JISA"

STATEMENT = """\
\ufeffAccount ,Junior ISA
Timeframe,Last 90 days
Transaction type,All Transactions
Investment name,All Investments
Valuations,"£1,015.00"
Account Number,AS00000000

Order date,Completion date,Transaction type,Investments,Product Wrapper,Account Number,Source investment,Amount,Quantity,Price per unit,Reference Number,Status,
24 Apr 2025,25 Apr 2025,Sell For Switch,"Fidelity Cash Fund W - ACC",Junior ISA,AS00000000,,-1015.00,882.61,1.15,1003,Completed,
24 Apr 2025,29 Apr 2025,Buy For Switch,"HSBC FTSE All World Index Fund C Acc",Junior ISA,AS00000000,,1015.00,341.75,2.97,1004,Completed,
31 Dec 2024,02 Jan 2025,Buy,"Fidelity Cash Fund W - ACC",Junior ISA,AS00000000,,1000.00,882.61,1.13,1002,Completed,
30 Dec 2024,30 Dec 2024,Cash In Lump Sum,"Cash",Junior ISA,AS00000000,"Cash",1000.00,1000,1,1001,Completed,
"""  # noqa: E501


def test_switch(tmp_db, tmp_cfg, tmp_path):
    """Selling takes units away, though the statement's quantities are all positive"""
    path = tmp_path / "statement.csv"
    path.write_text(STATEMENT)

    def process():
        icfg = config.Importer(module="csv", source="test", account=ACCOUNT)
        with tmp_db.begin() as tx:
            return CSVImporter(tmp_cfg, icfg).process(tx, path)

    process()
    with tmp_db.begin() as tx:
        postings = list(tx.query(models.Posting).order_by("timestamp, id"))
        units = [(p.currency, p.amount, p.cost_amount) for p in postings if p.currency != "GBP"]
        assert sorted(units) == [
            ("BD1RHT8", Decimal("-882.61"), Decimal("-1015.00")),
            ("BD1RHT8", Decimal("882.61"), Decimal("1000.00")),
            ("BMJJJF9", Decimal("341.75"), Decimal("1015.00")),
        ]
        assert sum(p.amount for p in postings if p.currency == "GBP") == 0
        assert checks.integrity(tx)

    process()  # nothing new the second time
    with tmp_db.begin() as tx:
        assert tx.query(models.Posting).count() == len(postings)
    assert len(data.Journal.open(tmp_cfg)) == 1
