import argparse
import asyncio
import inspect
import logging
import shutil
import tempfile
import webbrowser
from collections.abc import Callable
from functools import partial
from pathlib import Path

import playwright
from rich import print
from rich.logging import RichHandler
from textual_serve.server import Server

from . import checks, config, data, db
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


def rename_account_entry(log, entry, old, new):
    if isinstance(entry, data.AddAssertionEntry):
        if entry.account == old:
            print(f"{log.timestamp}: {log.description} renamed {old}->{new}")
            return entry._replace(account=new)
    elif isinstance(entry, data.AddPostingEntry):
        if entry.account == old:
            print(f"{log.timestamp}: {log.description} renamed {old}->{new}")
            return entry._replace(account=new)
    elif isinstance(entry, data.UpdateAccountEntry):
        if entry.name == old:
            if entry.updates == {"name": new}:
                print(f"{log.timestamp}: {log.description} redundant")
                return None
            print(f"{log.timestamp}: {log.description} renamed {old}->{new}")
            return entry._replace(name=new)
        if entry.updates.get("name") == old:
            print(f"{log.timestamp}: {log.description} renamed {old}->{new}")
            return entry._replace(updates={**entry.updates, "name": new})
    elif isinstance(entry, data.UpdatePostingEntry):
        if (account := entry.updates.get("account")) and account == old:
            print(f"{log.timestamp}: {log.description} renamed {old}->{new}")
            return entry._replace(updates={**entry.updates, "account": new})
    # unaffected: UpdateTransactionEntry, DeletePostingEntry
    return entry


def rename_account(i, log, old, new):
    log.entries = list(filter(None, (rename_account_entry(log, entry, old, new) for entry in log.entries)))
    return log


class Commands:
    def __init__(self):
        self.cfg = config.load()

    def import_(self, args):
        conn = db.connect(self.cfg.data)
        with conn.begin() as tx:
            db.create_schema(tx)

        matches = [i for i in self.cfg.importers if i.module == args.format and i.source == args.source]
        if matches:
            icfg = matches[0]
        else:
            raise ValueError(f"Importer not found for format '{args.format}' and source '{args.source}'")
        mod = __import__(f"gold.importers.{args.format}", fromlist=["gold.importers"])
        importer = mod.Importer(self.cfg, icfg)
        result = importer.run(conn, force=True, debug=args.debug)
        if inspect.isawaitable(result):
            result = asyncio.run(result)
        print(str(result))

    def journal(self, args):
        journal = data.Journal.open(self.cfg)
        match args.journal:
            case "drop":
                ids = expand_ids(args.id, len(journal))
                rebuild(self.cfg, journal, lambda i, log: None if i in ids else log)

            case "rebuild":
                rebuild(self.cfg, journal)

            case "rename":
                rebuild(self.cfg, journal, partial(rename_account, old=args.old, new=args.new))

            case "show":
                ids = expand_ids(args.id, len(journal))
                for i, log in enumerate(journal):
                    if not ids or i in ids:
                        print(f"{i:05d}: {log.timestamp}: {log.description}\n{log!r}")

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
        import_parser.add_argument("source")
        import_parser.add_argument("--account")
        import_parser.add_argument("--debug", action="store_true")
        import_parser.set_defaults(func=self.import_)

        journal_parser = subparsers.add_parser("journal")
        journal_parser.set_defaults(func=self.journal)
        journal_subparsers = journal_parser.add_subparsers(dest="journal")
        journal_subparsers.add_parser("list")
        journal_subparsers.add_parser("rebuild")
        journal_rename_parser = journal_subparsers.add_parser("rename")
        journal_rename_parser.add_argument("old")
        journal_rename_parser.add_argument("new")
        journal_show_parser = journal_subparsers.add_parser("show")
        journal_show_parser.add_argument("id", nargs="*")
        journal_drop_parser = journal_subparsers.add_parser("drop")
        journal_drop_parser.add_argument("id", nargs="+")

        web_parser = subparsers.add_parser("web")
        web_parser.set_defaults(func=self.web)

        ui_parser = subparsers.add_parser("ui")
        ui_parser.set_defaults(func=self.ui)

        return parser


def rebuild(
    cfg: config.Config, journal: data.Journal, fn: Callable[[int, data.Log], data.Log | None] = lambda i, log: log
):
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
                new_log = fn(i, log)
                if new_log is None:
                    print(f"Dropped {i:05d}: {log.timestamp:%x %X}: {log.description}")
                    continue
                try:
                    new_journal.write(new_log, new_tx, commit=False)
                except Exception:
                    print(f"Exception on entry {i}:\n{new_log!r}")
                    raise
            # Optimised commit once
            new_tx.commit()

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
    venv = Path.cwd() / ".venv"
    handler = RichHandler(rich_tracebacks=True, tracebacks_suppress=[str(venv)])
    logging.basicConfig(
        level=level,
        datefmt="[%X]",
        format="%(message)s",
        handlers=[handler],
    )
    logging.root.setLevel(level)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def main():
    commands = Commands()
    parser = commands.create_parser()
    args = parser.parse_args()
    if args.func != commands.ui:  # UI configures the logging itself
        configure_logging(args)
    args.func(args)


if __name__ == "__main__":
    main()
