import asyncio
import inspect
import logging

from gold import config
from gold import db
from gold import utils


async def check_all(conn: db.Connection, cfg: config.Config):
    total_stats = utils.ImportStats()
    awaitables = []
    for icfg in cfg.importers:
        mod = __import__("gold.importers.%s" % icfg.module, fromlist=["gold.importers"])
        importer = mod.create(cfg)
        try:
            result = importer.run(conn, icfg)
            if inspect.isawaitable(result):
                awaitables.append(result)
            else:
                total_stats += result
        except Exception:
            logging.exception("%s import failed", icfg.module)

    results = await asyncio.gather(*awaitables, return_exceptions=True)
    failures = [r for r in results if isinstance(r, Exception)]
    stats = [r for r in results if not isinstance(r, Exception)]
    for stat in stats:
        total_stats += stat
    for failure in failures:
        logging.exception("%s imported failed", failure)

    return total_stats
