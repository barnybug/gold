import argparse
import csv

from pathlib import Path

from .csv import Header
from .. import config
from .. import data
from .. import db
from .. import models
from .. import utils


class Importer:
    def __init__(self, cfg: config.Config):
        self.cfg = cfg

    def process(self, tx: db.Transaction, path: Path, args: argparse.Namespace):
        journal = data.Journal.open(self.cfg)
        with path.open() as f:
            reader = csv.reader(f)
            header = Header(next(reader))

            account_col = header.required("account")
            open_col = header.optional("open")
            close_col = header.optional("close")

            entries = []
            dates = []
            for row in reader:
                account_name = row[account_col]
                updates = {}
                if open_col and row[open_col]:
                    opened = utils.parse_timestamp(row[open_col])
                    dates.append(opened)
                    updates["opened"] = opened
                if close_col and row[close_col]:
                    closed = utils.parse_timestamp(row[close_col])
                    dates.append(closed)
                    updates["closed"] = closed

                if updates:
                    entry = data.UpdateAccountEntry(account_name, updates)
                    entries.append(entry)

            if not entries:
                return utils.ImportStats()

            created = journal.log(
                tx,
                entries,
                description=f"Accounts import of {path}",
                source={"accounts": str(path)},
            )
            return utils.ImportStats(
                len(entries),
                created,
                min(dates, default=None),
                max(dates, default=None),
            )

    def run(self, conn: db.Connection, args: argparse.Namespace):
        total_stats = utils.ImportStats()

        files = args.source
        for path in files:
            print(f"Importing '{path}'... ", end="", flush=True)
            with conn.begin() as tx:
                stats = self.process(tx, Path(path), args)
            total_stats += stats
        return total_stats


def create(cfg: config.Config):
    return Importer(cfg)
