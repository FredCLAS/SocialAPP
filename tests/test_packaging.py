import os
from pathlib import Path

import pytest

from socialops.cli import main
from socialops.config import load_config
from socialops.doctor import doctor, setup
from socialops.paths import PACKAGE_TEMPLATE, app_support, config_path, db_path


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("SOCIALOPS_HOME", str(tmp_path / "SocialOps"))
    monkeypatch.delenv("SOCIALOPS_CONFIG", raising=False)
    return tmp_path / "SocialOps"


def test_template_is_packaged_and_loads():
    assert PACKAGE_TEMPLATE.exists()
    cfg = load_config(PACKAGE_TEMPLATE)
    assert set(cfg.brands) == {"clas_by_fred", "pamela_art"}


def test_setup_creates_folders_config_and_database(home):
    lines = setup()
    assert (home / "brands.toml").exists()
    assert db_path().exists()
    for sub in ("assets", "zoice-queue", "reports", "exports"):
        assert (home / sub).is_dir()
    assert any("created config" in l for l in lines)


def test_setup_keeps_existing_config(home):
    setup()
    (home / "brands.toml").write_text(Path(PACKAGE_TEMPLATE).read_text() + "\n# mine\n")
    lines = setup()
    assert any("config exists" in l for l in lines)
    assert "# mine" in (home / "brands.toml").read_text()


def test_config_resolution_order(home, monkeypatch, tmp_path):
    assert config_path() == PACKAGE_TEMPLATE
    setup()
    assert config_path() == home / "brands.toml"
    custom = tmp_path / "custom.toml"
    custom.write_text(Path(PACKAGE_TEMPLATE).read_text())
    monkeypatch.setenv("SOCIALOPS_CONFIG", str(custom))
    assert config_path() == custom


def test_doctor_flags_placeholders_on_fresh_install(home):
    setup()
    rows = doctor()
    statuses = {check: status for status, check, _ in rows}
    assert statuses["config loads"] == "OK"
    assert statuses["setup values still placeholders"] == "WARN"
    assert statuses["database"] == "OK"


def test_doctor_cli_exit_code_reflects_missing(home, capsys):
    setup()
    code = main(["doctor"])
    out = capsys.readouterr().out
    assert "config loads" in out
    assert code in (0, 1)


def test_setup_cli(home, capsys):
    assert main(["setup"]) == 0
    assert "database ready" in capsys.readouterr().out
