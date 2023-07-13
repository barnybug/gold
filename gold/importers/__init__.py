import asyncio
import inspect
import logging

from gold import config
from gold import db
from gold import utils


async def check_all(conn: db.Connection, cfg: config.Config, force: bool):
    total_stats = utils.ImportStats()
    awaitables = []

    async def call_importer(importer, icfg):
        try:
            result = importer.run(conn, icfg, force=force)
            if inspect.isawaitable(result):
                return await result
            return result
        except Exception:
            logging.exception("%s (%s) import failed", icfg.module, icfg.source)
        return None

    for icfg in cfg.importers:
        mod = __import__("gold.importers.%s" % icfg.module, fromlist=["gold.importers"])
        importer = mod.create(cfg)
        awaitable = call_importer(importer, icfg)
        awaitables.append(awaitable)

    results = await asyncio.gather(*awaitables, return_exceptions=True)
    for r in results:
        if r is not None:
            total_stats += r

    return total_stats
