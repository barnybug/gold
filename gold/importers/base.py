from ..config import Config, Importer


class Importer:
    def __init__(self, cfg: config.Config, icfg: config.Importer):
        self.cfg = cfg
        self.icfg = icfg
        self.logger = logging.getLogger(self.__module__.split(".")[-1])
