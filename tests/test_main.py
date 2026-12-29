from pathlib import Path

import pytest
from helpers import sample_posting

from gold import checks, config, data, db, models
from gold.__main__ import Commands, backup_and_replace, rebuild


@pytest.fixture
def cfg(tmp_path):
    return config.Config(data=tmp_path / "data", importers=[])


def populate(cfg, balanced: bool):
    journal = data.Journal.open(cfg)
    with db.connect(cfg.data).begin() as tx:
        db.create_schema(tx)
        p1 = sample_posting(1)
        p2 = sample_posting(2, cost_amount=-p1.cost_amount if balanced else p1.cost_amount)
        entries = [data.AddPostingEntry(p, "Assets:Test", "yes") for p in (p1, p2)]
        journal.log(tx, entries, "Entry", {})
        assert checks.integrity(tx) is balanced
    return journal


@pytest.fixture
def run(cfg, monkeypatch):
    def run(*argv):
        monkeypatch.setattr(config, "load", lambda: cfg)
        args = Commands().create_parser().parse_args(argv)
        args.func(args)

    return run


def test_journal_list(cfg, run, capsys):
    journal = data.Journal.open(cfg)
    descriptions = ["First", "Not [bold]markup[/] " + "x" * 200]
    for description in descriptions:
        journal.log(None, [], description, {})
    run("journal")
    lines = capsys.readouterr().out.splitlines()
    assert lines == [f"{i:05d}: {log.timestamp}: {log.description}" for i, log in enumerate(journal)]


def test_journal_show(cfg, run, capsys):
    journal = data.Journal.open(cfg)
    for key in (b"[/a]:Art:", b"[/b]", b"[/c]"):  # invalid as markup, and has an emoji code
        journal.log(None, [data.DeletePostingEntry(key)], "Delete", {})
    run("journal", "show", "0", "-1")
    out = capsys.readouterr().out
    assert "00000: " in out and "[/a]:Art:" in out
    assert "00002: " in out and "[/c]" in out
    assert "[/b]" not in out


def test_rebuild(cfg):
    journal = populate(cfg, balanced=True)
    (cfg.data / "csv.state").write_text("state")
    rebuild(cfg, journal)
    assert (cfg.data / "csv.state").read_text() == "state"
    assert sorted(p.name for p in cfg.data.parent.iterdir()) == ["data", "data.backup"]
    with db.connect(cfg.data).begin() as tx:
        assert tx.query(models.Posting).count() == 2


def test_rebuild_stops_on_failed_integrity(cfg):
    journal = populate(cfg, balanced=False)
    before = (cfg.data / "gold.db").stat().st_ino
    with pytest.raises(SystemExit, match="Integrity checks failed"):
        rebuild(cfg, journal)
    assert (cfg.data / "gold.db").stat().st_ino == before
    assert not cfg.data.with_suffix(".backup").exists()

    rebuild(cfg, journal, force=True)
    assert cfg.data.with_suffix(".backup").exists()


def test_rebuild_outdated_database(cfg):
    journal = populate(cfg, balanced=True)
    with db.connect(cfg.data).begin() as tx:
        tx.execute("PRAGMA user_version = 0")
    with pytest.raises(db.SchemaVersionError):
        db.connect(cfg.data)
    rebuild(cfg, journal)
    with db.connect(cfg.data).begin() as tx:
        assert tx.query(models.Posting).count() == 2


@pytest.mark.parametrize("failing", ["data", "data.new"])
def test_backup_and_replace_reverts(tmp_path, monkeypatch, failing):
    for name in ("data", "data.backup", "new"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "gold.db").write_text(name)

    rename = Path.rename

    def fail(self, target):
        if self.name == failing:
            raise OSError("failed")
        return rename(self, target)

    monkeypatch.setattr(Path, "rename", fail)
    with pytest.raises(OSError, match="failed"):
        backup_and_replace(tmp_path / "data", tmp_path / "new")
    assert (tmp_path / "data" / "gold.db").read_text() == "data"
    assert (tmp_path / "data.backup" / "gold.db").read_text() == "data.backup"
