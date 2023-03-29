import argparse
import logging
from pathlib import Path
import shutil
import tempfile

from . import checks
from . import config
from . import db
from . import data
from .ui.app import GoldApp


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

    def journal(self, args):
        journal = data.Journal.open(self.cfg)
        match args.journal:
            case "drop":
                ids = set(args.id)
                rebuild(self.cfg, journal, drop=ids)

            case "rebuild":
                rebuild(self.cfg, journal, drop=set())

            case _:
                for i, log in enumerate(journal):
                    print(f"{i:05d}: {log.timestamp}: {log.description}")

    def check(self, args):
        conn = db.connect(self.cfg.data)
        with conn.begin() as tx:
            checks.integrity(tx)

    def ui(self, args):
        app = GoldApp()
        app.run()

    def create_parser(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("-l", "--log-level", type=str)
        subparsers = parser.add_subparsers(required=True)

        check_parser = subparsers.add_parser("check")
        check_parser.set_defaults(func=self.check)

        import_parser = subparsers.add_parser("import")
        import_parser.add_argument("format")
        import_parser.add_argument("source", nargs="*")
        import_parser.add_argument("--account")
        import_parser.set_defaults(func=self.import_)

        journal_parser = subparsers.add_parser("journal")
        journal_parser.set_defaults(func=self.journal)
        journal_subparsers = journal_parser.add_subparsers(dest="journal")
        journal_subparsers.add_parser("list")
        journal_subparsers.add_parser("rebuild")
        journal_drop_parser = journal_subparsers.add_parser("drop")
        journal_drop_parser.add_argument("id", nargs="+", type=int)

        ui_parser = subparsers.add_parser("ui")
        ui_parser.set_defaults(func=self.ui)

        return parser


def rebuild(cfg: config.Config, journal: data.Journal, drop: set[int]):
    print("Checking existing integrity:")
    conn = db.connect(cfg.data)
    with conn.begin() as tx:
        checks.integrity(tx)

    with tempfile.TemporaryDirectory() as tempdir:
        with db.connect(Path(tempdir)).begin() as new_tx:
            print("Replaying journal...")
            tempdir = Path(tempdir)
            db.create_schema(new_tx)
            # Copy entries to a new journal
            new_journal = data.Journal(tempdir)
            for i, log in enumerate(journal):
                # if i == 59:
                #     # replace
                #     t = data.Journal(Path("~/Sync/gold/temp").expanduser())
                #     log = list(t)[0]
                #     print(f"Replaced {i:05d}: {log.timestamp:%x %X}: {log.description}")
                if i in drop:
                    print(f"Dropped {i:05d}: {log.timestamp:%x %X}: {log.description}")
                    continue
                new_journal.write(log, new_tx)
                new_tx.commit()
                print(f"Replayed {i:05d}: {log.timestamp:%x %X}: {log.description}")

            print("Checking new integrity:")
            checks.integrity(new_tx)

        backup_and_replace(cfg.data, tempdir)


def backup_and_replace(old: Path, new: Path):
    # Copy other files over
    for path in old.iterdir():
        if path.name in ("journal.tx", "gold.db"):
            continue
        shutil.copy(path, new)

    # Backup old data directory
    backup_path = old.with_suffix(".backup")
    if backup_path.exists():
        shutil.rmtree(backup_path)
    old.rename(backup_path)
    print(f"Backup saved at {backup_path}")

    try:
        # Replace data directory
        shutil.move(new, old)
    except Exception as ex:
        print(f"Failed: {ex}")
        print(f"Reverted backup to {old}")
        backup_path.rename(old)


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
