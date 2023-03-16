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


class Commands:
    def __init__(self):
        self.cfg = config.load()

    def import_(self, args):
        conn = db.connect(self.cfg.data)
        with conn.begin() as tx:
            db.create_schema(tx)

        mod = __import__("gold.importers.%s" % args.format, fromlist=["gold.importers"])
        importer = mod.create(self.cfg)
        stats = importer.run(conn, args)
        print(stats)

    def rebuild(self, args):
        db.clear(self.cfg.data)
        conn = db.connect(self.cfg.data)
        with conn.begin() as tx:
            db.create_schema(tx)

        with conn.begin() as tx:
            journal = data.Journal.open(self.cfg)
            journal.replay(tx)
        # TODO
        # with conn.begin() as tx:
        #     checks.fix_unbalanced(tx)

    def journal(self, args):
        journal = data.Journal.open(self.cfg)
        match args.journal:
            case "drop":
                ids = set(args.id)
                with tempfile.TemporaryDirectory() as tempdir, db.connect(
                    Path(tempdir)
                ).begin() as new_tx:
                    tempdir = Path(tempdir)
                    db.create_schema(new_tx)
                    # Copy entries to a new journal
                    new_journal = data.Journal(tempdir)
                    for i, log in enumerate(journal):
                        if i in ids:
                            print(
                                f"Dropped {i:05d}: {log.timestamp}: {log.description}"
                            )
                            continue
                        new_journal.write(log, new_tx)
                        new_tx.commit()
                        print(f"Replayed {i:05d}: {log.timestamp}: {log.description}")

                    # Backup old data directory
                    backup_path = self.cfg.data.with_suffix(".backup")
                    if backup_path.exists():
                        shutil.rmtree(backup_path)
                    self.cfg.data.rename(backup_path)
                    print(f"Backup saved at {backup_path}")

                    # Replace data directory
                    tempdir.rename(self.cfg.data)

            case _:
                for i, log in enumerate(journal):
                    print(f"{i:05d}: {log.timestamp}: {log.description}")

    def balance(self, args):
        balance.balance()

    def check(self, args):
        conn = db.connect(self.cfg.data)
        with conn.begin() as tx:
            checks.integrity(tx)

    def create_parser(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("-l", "--log-level", type=str)
        subparsers = parser.add_subparsers(required=True)

        balance_parser = subparsers.add_parser("balance")
        balance_parser.set_defaults(func=self.balance)

        check_parser = subparsers.add_parser("check")
        check_parser.set_defaults(func=self.check)

        import_parser = subparsers.add_parser("import")
        import_parser.add_argument("format", choices=["csv", "truelayer"])
        import_parser.add_argument("source", nargs="*")
        import_parser.add_argument("--account")
        import_parser.set_defaults(func=self.import_)

        journal_parser = subparsers.add_parser("journal")
        journal_parser.set_defaults(func=self.journal)
        journal_subparsers = journal_parser.add_subparsers(dest="journal")
        journal_subparsers.add_parser("list")
        journal_drop_parser = journal_subparsers.add_parser("drop")
        journal_drop_parser.add_argument("id", nargs="+", type=int)

        rebuild_parser = subparsers.add_parser("rebuild")
        rebuild_parser.set_defaults(func=self.rebuild)
        return parser


def configure_logging(args):
    if args.log_level:
        level = getattr(logging, args.log_level)
        logging.basicConfig(level=level, format="%(levelname)s %(message)s")
        logging.root.setLevel(level)


def main():
    commands = Commands()
    parser = commands.create_parser()
    args = parser.parse_args()
    configure_logging(args)
    args.func(args)


if __name__ == "__main__":
    main()
