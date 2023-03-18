from .. import config


def load_plugin(name: str, cfg: config.Config):
    mod = __import__("gold.plugins.%s" % name, fromlist=["gold.plugins"])
    return mod.create(cfg)


def load_plugins(cfg: config.Config, plugins: list[str]):
    return [load_plugin(name, cfg) for name in plugins]
