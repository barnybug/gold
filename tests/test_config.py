from pathlib import Path

import pytest

from gold import config


def load(tmp_path, text: str) -> config.Config:
    path = tmp_path / "gold.toml"
    path.write_text(text)
    return config.load(path)


def test_load(tmp_path):
    cfg = load(
        tmp_path,
        """
data = "~/data"
[balance]
plugins = ["similar"]
[[importers]]
module = "csv"
source = "x.csv"
[importers.csv]
date = "Date"
[rules.tidy]
description = { regex = "^A" }
set_payee = "B"
""",
    )
    assert cfg.data == Path.home() / "data"
    assert cfg.documents == Path("documents")
    assert cfg.balance.plugins == ["similar"]
    assert cfg.importers[0].csv == config.CSV(date="Date")
    assert cfg.rules == [config.Rule("tidy", {"description": {"regex": "^A"}, "set_payee": "B"})]
    assert cfg.truelayer is None


def test_load_minimal(tmp_path):
    cfg = load(tmp_path, "importers = []")
    assert cfg.rules == []
    assert cfg.balance.plugins == []


def test_load_errors_are_readable_without_values(tmp_path):
    text = """
[truelayer]
client_id = "id"
client_secret = ["hunter2"]
[[importers]]
module = "csv"
sauce = "x.csv"
"""
    with pytest.raises(config.ConfigError) as ex:
        load(tmp_path, text)
    message = str(ex.value)
    assert "importers.0.sauce: unknown setting" in message
    assert "importers.0.source: required setting is missing" in message
    assert "truelayer.client_secret: " in message
    assert "hunter2" not in message
    assert ex.value.__context__ is None


def test_load_missing_or_malformed(tmp_path):
    with pytest.raises(config.ConfigError, match="Unable to read"):
        config.load(tmp_path / "missing.toml")
    with pytest.raises(config.ConfigError, match="Invalid TOML"):
        load(tmp_path, "importers = [")
