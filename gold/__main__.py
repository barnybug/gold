import argparse
import logging
from pathlib import Path
import shutil
import tempfile
import webbrowser

from rich import print
from rich.logging import RichHandler
from textual_serve.server import Server

from . import checks
from . import config
from . import db
from . import data
from .ui.app import GoldApp


def expand_ids(ids: str, length: int):
    def expand(s: str):
        if s[0] == "-":
            return [length + int(s)]
        elif s == "last":
            return [length - 1]
        if "-" in s:
            a, b = map(int, s.split("-"))
            return range(a, b + 1)
        return [int(s)]

    return {id for s in ids for id in expand(s)}


class Commands:
    def __init__(self):
        self.cfg = config.load()

    def import_(self, args):
        conn = db.connect(self.cfg.data)
        with conn.begin() as tx:
            db.create_schema(tx)

        mod = __import__(f"gold.importers.{args.format}", fromlist=["gold.importers"])
        importer = mod.create(self.cfg)
        stats = importer.run(conn, sources=args.source)
        print(str(stats))

    def journal(self, args):
        journal = data.Journal.open(self.cfg)
        match args.journal:
            case "drop":
                ids = expand_ids(args.id, len(journal))
                rebuild(self.cfg, journal, drop=ids)

            case "rebuild":
                rebuild(self.cfg, journal, drop=set())

            case "show":
                ids = expand_ids(args.id, len(journal))
                for i, log in enumerate(journal):
                    if i in ids:
                        print(f"{i:05d}: {log.timestamp}: {log.description}\n{log}")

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

    def web(self, args):
        webbrowser.open("http://localhost:8000")
        server = Server("textual run gold.ui.app:GoldApp")
        server.serve()

    def create_parser(self):
        parser = argparse.ArgumentParser()
        parser.add_argument(
            "-l",
            "--log-level",
            type=str,
            choices=logging._levelToName.values(),
            default="INFO",
        )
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
        journal_show_parser = journal_subparsers.add_parser("show")
        journal_show_parser.add_argument("id", nargs="+")
        journal_drop_parser = journal_subparsers.add_parser("drop")
        journal_drop_parser.add_argument("id", nargs="+")

        web_parser = subparsers.add_parser("web")
        web_parser.set_defaults(func=self.web)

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
    level = getattr(logging, args.log_level)
    logging.basicConfig(
        level=level,
        datefmt="[%X]",
        format="%(message)s",
        handlers=[RichHandler()],
    )
    logging.root.setLevel(level)


def main():
    commands = Commands()
    parser = commands.create_parser()
    args = parser.parse_args()
    if args.func != commands.ui:  # UI configures the logging itself
        configure_logging(args)
    args.func(args)


if __name__ == "__main__":
    main()
