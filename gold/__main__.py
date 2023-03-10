import argparse
from pathlib import Path

from . import config
from . import db
from . import importers


def update(args):
    if args.purge:
        db.clear()

    cfg = config.load()

    conn = db.connect()
    cu = conn.cursor()
    rows = 0

    documents = Path(cfg.documents)
    for child in documents.rglob("*"):
        if child.is_dir():
            continue

        account_name = str(child.parent.relative_to(documents)).replace("/", ":")

        for importer_config in cfg.importers:
            if importer_config.match.search(str(child)):
                if importer_config.format == "csv":
                    importer = importers.CSVImporter(importer_config)
                rows += importer.process(child, cu, account_name)
                break
        else:
            print(f"Not sure how to process '{child}'")
    conn.commit()

    print(f"Imported {rows} rows in successfully")

    # (res,) = cu.execute("SELECT SUM(amount*100)/100 FROM postings").fetchone()
    # print(res)

    # total = 0
    # for name, amount in cu.execute("SELECT name, amount FROM postings"):
    #     amount = decimal.Decimal(amount)
    #     total += amount
    # print(total)

def create_parser():
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(required=True)
    update_parser = subparsers.add_parser("update")
    update_parser.set_defaults(func=update)
    update_parser.add_argument("--purge", action="store_true", help="Clear database first")
    return parser


def main():
    parser = create_parser()
    args = parser.parse_args()
    args.func(args)
