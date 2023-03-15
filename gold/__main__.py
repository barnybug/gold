import argparse
import logging

from . import balance
from . import checks
from . import config
from . import db
from . import data


def import_command(args):
    cfg = config.load()
    conn = db.connect()
    with conn.begin() as tx:
        db.create_schema(tx)

    mod = __import__("gold.importers.%s" % args.format, fromlist=["gold.importers"])
    importer = mod.create(cfg)
    stats = importer.run(conn, args)
    print(stats)


def rebuild_command(args):
    cfg = config.load()
    db.clear()
    conn = db.connect()
    with conn.begin() as tx:
        db.create_schema(tx)

    storage = data.Storage(cfg.data)
    stats = storage.rebuild(conn)
    print(stats)
    # TODO
    # with conn.begin() as tx:
    #     checks.fix_unbalanced(tx)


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
