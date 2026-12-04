from pathlib import Path

import pytest

import socialops.crm_sync as crm
from socialops.config import load_config
from socialops.crm_sync import COLUMNS, SyncError, safe_cell, sync
from socialops.db import connect, migrate_up
from socialops.guard import Guard
from socialops.secrets import MemorySecretStore


class FakeSheet:
    """Minimal Sheets v4 stand-in: stores rows, applies batch updates like the real API."""
    def __init__(self, rows=None):
        self.rows = [list(r) for r in (rows or [])]
        self.calls = []

    def __call__(self, method, url, body, headers):
        self.calls.append((method, url, body))
        if method == "GET":
            return 200, {"values": [list(r) for r in self.rows]}
        if method == "POST" and url.endswith("/values:batchUpdate"):
            for d in body["data"]:
                row_no = int(d["range"].split("!")[1].split(":")[0][1:])
                while len(self.rows) < row_no:
                    self.rows.append([])
                self.rows[row_no - 1] = list(d["values"][0])
            return 200, {}
        return 404, {}


@pytest.fixture
def cfg(tmp_path):
    text = Path("config/brands.toml").read_text()
    text = text.replace('spreadsheet_id = "REPLACE_SPREADSHEET_ID"', 'spreadsheet_id = "SHEET123"')
    text = text.replace('client_id = ""\n', 'client_id = "test-google-client"\n', 1)
    text = text.replace("REPLACE_", "TEST_")
    p = tmp_path / "brands.toml"
    p.write_text(text)
    return load_config(p)


@pytest.fixture
def conn(tmp_db):
    c = connect(tmp_db)
    migrate_up(c)
    c.execute("INSERT INTO brands (key, display_name, website) VALUES ('clas_by_fred', 'CLAS by Fred', 'https://classbyfred.com')")
    c.execute("INSERT INTO leads (brand_key, company, domain, sector, city, state, import_source, stage, email, email_check) "
              "VALUES ('clas_by_fred', 'Bay Dental', 'baydental.com', 'Dental', 'Jacksonville', 'FL', 'list.csv', "
              "'found', 'front@baydental.com', 'mx_ok')")
    c.execute("INSERT INTO leads (brand_key, company, domain, sector, city, state, import_source, stage) "
              "VALUES ('clas_by_fred', 'Smith CPA', 'smithcpa.com', 'CPA', 'Orange Park', 'FL', 'list.csv', 'contacted')")
    c.commit()
    yield c
    c.close()


@pytest.fixture
def store():
    return MemorySecretStore()


@pytest.fixture(autouse=True)
def fake_refresh(monkeypatch):
    monkeypatch.setattr(crm, "refresh_google", lambda store, cid, url, transport=None: "GTOKEN")


def run(conn, cfg, transport, store=None, dry=False):
    return sync(conn, cfg, "clas_by_fred", store or MemorySecretStore(), Guard(dry_run=dry), transport=transport)


def sheet_writes(transport):
    return [b for m, u, b in transport.calls if m == "POST"]


def test_dry_run_makes_no_calls(conn, cfg):
    fake = FakeSheet()
    rep = run(conn, cfg, fake, dry=True)
    assert fake.calls == [] and rep.pushed == 2


def test_first_sync_writes_header_and_rows(conn, cfg):
    fake = FakeSheet()
    rep = run(conn, cfg, fake)
    assert rep.header_written
    body = sheet_writes(fake)[-1]
    ranges = [d["range"] for d in body["data"]]
    assert ranges == ["Leads!A2:K2", "Leads!A3:K3"]
    assert body["data"][0]["values"][0][0] == "1"  # lead_id first, as the key
    assert body["data"][0]["values"][0][1] == "Bay Dental"


def test_second_sync_writes_nothing_when_in_step(conn, cfg):
    first = FakeSheet()
    run(conn, cfg, first)
    rows = [COLUMNS, ["1", "Bay Dental", "baydental.com", "Dental", "Jacksonville", "FL", "found",
                      "front@baydental.com", "", "mx_ok", "list.csv"],
            ["2", "Smith CPA", "smithcpa.com", "CPA", "Orange Park", "FL", "contacted", "", "", "none", "list.csv"]]
    again = FakeSheet(rows)
    rep = run(conn, cfg, again)
    assert rep.pushed == 0 and sheet_writes(again) == []


def test_only_app_columns_are_written(conn, cfg):
    fake = FakeSheet()
    run(conn, cfg, fake)
    for d in sheet_writes(fake)[-1]["data"]:
        assert d["range"].endswith(":K2") or d["range"].endswith(":K3") or d["range"].endswith(":K1") or ":K" in d["range"]
        assert "L" not in d["range"].split("!")[1]


def test_changed_stage_rewrites_row(conn, cfg):
    rows = [COLUMNS, ["1", "Bay Dental", "baydental.com", "Dental", "Jacksonville", "FL", "found",
                      "front@baydental.com", "", "mx_ok", "list.csv"]]
    conn.execute("UPDATE leads SET stage='qualified' WHERE id=1")
    conn.commit()
    fake = FakeSheet(rows)
    rep = run(conn, cfg, fake)
    assert rep.pushed == 2  # lead 1 stage changed; lead 2 is new
    first = sheet_writes(fake)[-1]["data"][0]
    assert first["range"] == "Leads!A2:K2" and first["values"][0][6] == "qualified"


def test_sheet_stage_edit_moves_lead_through_rules(conn, cfg):
    rows = [COLUMNS, ["2", "Smith CPA", "smithcpa.com", "CPA", "Orange Park", "FL", "replied", "", "", "none", "list.csv"]]
    fake = FakeSheet(rows)
    rep = run(conn, cfg, fake)
    assert any("contacted -> replied" in line for line in rep.pulled)
    assert conn.execute("SELECT stage FROM leads WHERE id=2").fetchone()[0] == "replied"
    ev = conn.execute("SELECT actor, detail FROM lead_events WHERE lead_id=2 ORDER BY id DESC LIMIT 1").fetchone()
    assert ev["actor"] == "crm-sheet"


def test_sheet_cannot_skip_the_qualification_gate(conn, cfg):
    rows = [COLUMNS, ["1", "Bay Dental", "baydental.com", "Dental", "Jacksonville", "FL", "qualified",
                      "front@baydental.com", "", "mx_ok", "list.csv"]]
    fake = FakeSheet(rows)
    rep = run(conn, cfg, fake)
    assert conn.execute("SELECT stage FROM leads WHERE id=1").fetchone()[0] == "found"
    assert any("needs an approval in the app" in line for line in rep.refused)
    # the app's value is written back, overriding the sheet edit
    assert sheet_writes(fake)[-1]["data"][0]["values"][0][6] == "found"


def test_unknown_stage_is_refused(conn, cfg):
    rows = [COLUMNS, ["2", "Smith CPA", "smithcpa.com", "CPA", "Orange Park", "FL", "bogus", "", "", "none", "list.csv"]]
    rep = run(conn, cfg, FakeSheet(rows))
    assert any("'bogus' is not a stage" in line for line in rep.refused)


def test_formula_like_values_are_neutralised():
    assert safe_cell("=HYPERLINK(\"x\")") == "'=HYPERLINK(\"x\")"
    assert safe_cell("+1 555") == "'+1 555"
    assert safe_cell("Normal Name") == "Normal Name"
    assert safe_cell(None) == ""


def test_live_needs_spreadsheet_id(conn):
    c = load_config(Path("config/brands.toml"))  # shipped config: spreadsheet_id is still a placeholder
    assert c.sheets.spreadsheet_id is None
    with pytest.raises(SyncError, match="spreadsheet_id"):
        sync(conn, c, "clas_by_fred", MemorySecretStore(), Guard(dry_run=False), transport=FakeSheet())
