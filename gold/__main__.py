import argparse
from pathlib import Path

from . import config
from . import db
from . import fetchers
from . import importers
from . import reconcile


def update(args):
    if args.purge:
        db.clear()

    cfg = config.load()

    conn = db.connect()
    with conn.begin() as tx:
        db.create_schema(tx)

    total_stats = importers.ImportStats()
    documents = cfg.documents
    print(f"Scanning {documents}...")
    for child in documents.rglob("*"):
        if child.is_dir():
            continue

        if documents == child.parent:
            account_name = ""
        else:
            account_name = str(child.parent.relative_to(documents)).replace("/", ":")

        for importer_config in cfg.importers:
            if importer_config.match.search(str(child)):
                print(f"Importing '{child.relative_to(documents)}'... ", end="")
                if importer_config.format == "csv":
                    importer = importers.CSVImporter(importer_config)
                else:
                    print(f"unknown format: {format}")
                    continue

                with conn.begin() as tx:
                    stats = importer.process(child, tx, account_name)
                print(stats)
                total_stats += stats
                break
        else:
            print(f"Not sure how to process '{child}'")

    conn.conn.commit()
    print(f"Imported {total_stats}")

def check(args):
    reconcile.reconcile()

def fetch(args):
    cfg = config.load()

    if cfg.truelayer:
        for key in cfg.truelayer.banks:
            f = fetchers.truelayer.Fetcher(cfg, key)
            f.run()

def create_parser():
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(required=True)
    fetch_parser = subparsers.add_parser("fetch")
    fetch_parser.set_defaults(func=fetch)
    update_parser = subparsers.add_parser("update")
    update_parser.set_defaults(func=update)
    update_parser.add_argument("--purge", action="store_true", help="Clear database first")
    check_parser = subparsers.add_parser("check")
    check_parser.set_defaults(func=check)
    return parser


def main():
    parser = create_parser()
    args = parser.parse_args()
    args.func(args)
