import argparse
import logging
from pathlib import Path
import shutil
import tempfile

from . import balance
from . import checks
from . import config
from . import db
from . import data


def import_command(args):
    cfg = config.load()
    conn = db.connect(cfg.data)
    with conn.begin() as tx:
        db.create_schema(tx)

    mod = __import__("gold.importers.%s" % args.format, fromlist=["gold.importers"])
    importer = mod.create(cfg)
    stats = importer.run(conn, args)
    print(stats)


def rebuild_command(args):
    cfg = config.load()
    db.clear(cfg.data)
    conn = db.connect(cfg.data)
    with conn.begin() as tx:
        db.create_schema(tx)

    with conn.begin() as tx:
        journal = data.Journal.open(cfg)
        journal.replay(tx)
    # TODO
    # with conn.begin() as tx:
    #     checks.fix_unbalanced(tx)


def journal_command(args):
    cfg = config.load()
    journal = data.Journal.open(cfg)
    match args.journal:
        case "drop":
            ids = set(args.id)
            with tempfile.TemporaryDirectory() as tempdir, db.connect(Path(tempdir)).begin() as new_tx:
                tempdir = Path(tempdir)
                db.create_schema(new_tx)
                # Copy entries to a new journal
                new_journal = data.Journal(tempdir)
                for i, log in enumerate(journal):
                    if i in ids:
                        print(f"Dropped {i:05d}: {log.timestamp}: {log.description}")
                        continue
                    new_journal.write(log, new_tx)
                    new_tx.commit()
                    print(f"Replayed {i:05d}: {log.timestamp}: {log.description}")

                # Backup old data directory
                backup_path = cfg.data.with_suffix(".backup")
                if backup_path.exists():
                    shutil.rmtree(backup_path)
                cfg.data.rename(backup_path)
                print(f"Backup saved at {backup_path}")

                # Replace data directory
                tempdir.rename(cfg.data)

        case _:
            for i, log in enumerate(journal):
                print(f"{i:05d}: {log.timestamp}: {log.description}")

def balance_command(args):
    balance.balance()


def check_command(args):
    print("TODO")


def create_parser():
    parser = argparse.ArgumentParser()
    parser.add_argument("-l", "--log-level", type=str)
    subparsers = parser.add_subparsers(required=True)

    balance_parser = subparsers.add_parser("balance")
    balance_parser.set_defaults(func=balance_command)

    check_parser = subparsers.add_parser("check")
    check_parser.set_defaults(func=check_command)

    import_parser = subparsers.add_parser("import")
    import_parser.add_argument("format", choices=["csv", "truelayer"])
    import_parser.add_argument("source", nargs="*")
    import_parser.add_argument("--account")
    import_parser.set_defaults(func=import_command)

    journal_parser = subparsers.add_parser("journal")
    journal_parser.set_defaults(func=journal_command)
    journal_subparsers = journal_parser.add_subparsers(dest="journal")
    journal_subparsers.add_parser("list")
    journal_drop_parser = journal_subparsers.add_parser("drop")
    journal_drop_parser.add_argument("id", nargs="+", type=int)

    rebuild_parser = subparsers.add_parser("rebuild")
    rebuild_parser.set_defaults(func=rebuild_command)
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


if __name__ == "__main__":
    main()
