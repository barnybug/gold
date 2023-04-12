import inspect
import logging

from gold import config
from gold import db
from gold import utils


async def check_all(conn: db.Connection, cfg: config.Config):
    total_stats = utils.ImportStats()
    for icfg in cfg.importers:
        mod = __import__("gold.importers.%s" % icfg.module, fromlist=["gold.importers"])
        importer = mod.create(cfg)
        result = importer.run(conn, icfg)
        try:
            total_stats += await result if inspect.isawaitable(result) else result
        except Exception:
            logging.exception("%s imported failed", icfg.module)
    return total_stats
