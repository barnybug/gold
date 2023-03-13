import argparse
import logging

from . import balance
from . import checks
from . import config
from . import db
from . import fetchers
from . import importers


def update_command(args):
    if args.purge:
        db.clear()

    cfg = config.load()

    conn = db.connect()
    with conn.begin() as tx:
        db.create_schema(tx)

    total_stats = importers.ImportStats()
    tx_lookup = {}
    documents = cfg.documents
    print(f"Scanning {documents}...")
    for child in documents.rglob("*"):
        if child.is_dir():
            continue

        if documents == child.parent:
            account_name = ""
        else:
            account_name = str(child.parent.relative_to(documents)).replace("/", ":")

        importer_configs = list(cfg.importers)
        # fallback defaults
        importer_configs.append(config.Importer(match="*.csv"))

        for importer_config in importer_configs:
            if importer_config.match.search(str(child)):
                print(
                    f"Importing '{child.relative_to(documents)}'... ",
                    end="",
                    flush=True,
                )
                # TODO: support custom importers
                if child.suffix == ".csv":
                    importer = importers.CSVImporter(importer_config)
                else:
                    print(f"unknown format: {child.suffix}")
                    continue

                with conn.begin() as tx:
                    stats = importer.process(child, tx, account_name, tx_lookup)
                print(stats)
                total_stats += stats
                break
        else:
            print(f"Not sure how to process '{child}'")

    print(f"Imported {total_stats}")

    with conn.begin() as tx:
        checks.fix_unbalanced(tx)


def balance_command(args):
    balance.balance()


def check_command(args):
    print("TODO")


def fetch_command(args):
    cfg = config.load()
    conn = db.connect()

    if cfg.truelayer:
        for key in cfg.truelayer.banks:
            f = fetchers.truelayer.Fetcher(cfg, key)
            with conn.begin() as tx:
                f.run(tx)


def create_parser():
    parser = argparse.ArgumentParser()
    parser.add_argument("-l", "--log-level", type=str)
    subparsers = parser.add_subparsers(required=True)
    balance_parser = subparsers.add_parser("balance")
    balance_parser.set_defaults(func=balance_command)
    check_parser = subparsers.add_parser("check")
    check_parser.set_defaults(func=check_command)
    fetch_parser = subparsers.add_parser("fetch")
    fetch_parser.set_defaults(func=fetch_command)
    update_parser = subparsers.add_parser("update")
    update_parser.set_defaults(func=update_command)
    update_parser.add_argument(
        "--purge", action="store_true", help="Clear database first"
    )
    return parser


def configure_logging(args):
    if args.log_level:
        level = getattr(logging, args.log_level)
        logging.basicConfig(level=level, format="%(levelname)s %(message)s")
        logging.root.setLevel(level)


def main():
    parser = create_parser()
    args = parser.parse_args()
    configure_logging(args)
    args.func(args)
