import asyncio
import inspect
import logging

from gold import config, db, utils


async def check_all(conn: db.Connection, cfg: config.Config, force: bool):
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
        try:
            mod = __import__(f"gold.importers.{icfg.module}", fromlist=["gold.importers"])
            importer = mod.create(cfg)
            awaitable = call_importer(importer, icfg)
            awaitables.append(awaitable)
        except Exception:
            logging.exception("Failed to create importer %s (%s)", icfg.module, icfg.source)
            continue

    return awaitables
