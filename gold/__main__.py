import argparse
import asyncio
import inspect
import logging
import shutil
import sys
import tempfile
import webbrowser
from collections.abc import Callable, Iterable
from functools import partial
from pathlib import Path

from rich import get_console, print
from rich.logging import RichHandler

from . import checks, config, data, db, utils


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


def write_summaries(logs: Iterable[tuple[int, data.Log]]):
    """Write a line for each journal entry.

    Written directly, as rich's print takes seconds for thousands of lines, and descriptions may
    contain [text] that it would treat as markup.
    """
    console = get_console()
    colour = console.color_system and not console.no_color
    cyan, green, reset = ("\x1b[1;36m", "\x1b[32m", "\x1b[0m") if colour else ("", "", "")
    try:
        sys.stdout.writelines(
            f"{cyan}{i:05d}{reset}: {green}{log.timestamp}{reset}: {log.description}\n" for i, log in logs
        )
        sys.stdout.flush()
    except BrokenPipeError:  # e.g. piped to head
        console.on_broken_pipe()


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
                rebuild(self.cfg, journal, lambda i, log: None if i in ids else log, force=args.force)

            case "rebuild":
                rebuild(self.cfg, journal, force=args.force)

            case "rename":
                rebuild(self.cfg, journal, partial(rename_account, old=args.old, new=args.new), force=args.force)

            case "show":
                logs = list(journal)
                ids = expand_ids(args.id, len(logs))
                for i, log in enumerate(logs):
                    if not ids or i in ids:
                        write_summaries([(i, log)])
                        get_console().print(repr(log), markup=False, emoji=False)

            case _:
                write_summaries(enumerate(journal))

    def check(self, args):
        conn = db.connect(self.cfg.data)
        with conn.begin() as tx:
            ok = checks.integrity(tx)
        if not ok:
            sys.exit(1)

    def ui(self, args):
        from .ui.app import GoldApp  # slow to import

        app = GoldApp()
        app.run()

    def web(self, args):
        from textual_serve.server import Server  # slow to import

        db.connect(self.cfg.data)  # fail now if it can't be opened, rather than in each browser session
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
        journal_rebuild_parser = journal_subparsers.add_parser("rebuild")
        journal_rename_parser = journal_subparsers.add_parser("rename")
        journal_rename_parser.add_argument("old")
        journal_rename_parser.add_argument("new")
        journal_show_parser = journal_subparsers.add_parser("show")
        journal_show_parser.add_argument("id", nargs="*")
        journal_drop_parser = journal_subparsers.add_parser("drop")
        journal_drop_parser.add_argument("id", nargs="+")
        for p in (journal_rebuild_parser, journal_rename_parser, journal_drop_parser):
            p.add_argument("--force", action="store_true", help="replace the database even if integrity checks fail")

        web_parser = subparsers.add_parser("web")
        web_parser.set_defaults(func=self.web)

        ui_parser = subparsers.add_parser("ui")
        ui_parser.set_defaults(func=self.ui)

        return parser


def rebuild(
    cfg: config.Config,
    journal: data.Journal,
    fn: Callable[[int, data.Log], data.Log | None] = lambda i, log: log,
    force: bool = False,
):
    print("Checking existing integrity:")
    try:
        conn = db.connect(cfg.data)
    except db.SchemaVersionError:
        print("Skipped, as the database is from another version of gold")
    else:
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
            ok = checks.integrity(new_tx)

        if not ok and not force:
            sys.exit("Integrity checks failed: database left unchanged. Use --force to replace it anyway.")

        backup_and_replace(cfg.data, tempdir)


def backup_and_replace(old: Path, new: Path):
    # Copy other files over
    for path in old.iterdir():
        if path.name in ("journal.tx", "gold.db"):
            continue
        shutil.copy(path, new)

    # Move alongside first, as this may be a slow copy between filesystems. Only renames are then
    # needed to replace the data directory, which can be cleanly reverted.
    staging_path = old.with_name(old.name + ".new")
    if staging_path.exists():
        shutil.rmtree(staging_path)
    shutil.move(new, staging_path)

    # Keep the previous backup until the data directory is replaced
    backup_path = old.with_suffix(".backup")
    previous_path = old.with_name(old.name + ".backup.old")
    if backup_path.exists():
        if previous_path.exists():
            shutil.rmtree(previous_path)
        backup_path.rename(previous_path)

    try:
        old.rename(backup_path)
        staging_path.rename(old)
    except Exception as ex:
        print(f"Failed: {ex}")
        if not old.exists():
            backup_path.rename(old)
        if previous_path.exists():
            previous_path.rename(backup_path)
        print(f"Reverted to original {old}")
        raise

    print(f"Backup saved at {backup_path}")
    if previous_path.exists():
        shutil.rmtree(previous_path)


def configure_logging(args):
    venv = Path.cwd() / ".venv"
    handler = RichHandler(rich_tracebacks=True, tracebacks_suppress=[str(venv)])
    level = getattr(logging, args.log_level)
    utils.configure_logging(level, [handler])


def main():
    try:
        commands = Commands()
    except config.ConfigError as ex:
        sys.exit(str(ex))
    parser = commands.create_parser()
    args = parser.parse_args()
    if args.func != commands.ui:  # UI configures the logging itself
        configure_logging(args)
    try:
        args.func(args)
    except db.SchemaVersionError as ex:
        sys.exit(str(ex))


if __name__ == "__main__":
    main()
