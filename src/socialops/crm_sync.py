"""Two-way CRM sync with a Google Sheet (one tab), using the Sheets v4 API.

Ownership:
- The app owns columns A to K (lead_id plus the lead columns). Notes typed in column L are never touched.
- The app writes its data each run. A row is rewritten only if its contents differ.
- Stage edits typed in the sheet are read first, then applied through the same stage rules as the app.
  A sheet edit cannot skip an approval: found -> qualified is refused and reported, and the app's value wins.
- Formula-like values (starting with = + - @) are stored as plain text.

Live runs need Google connected on this Mac (Keychain socialops.google). Dry-run makes no network calls.
"""

from __future__ import annotations

import json
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Callable

from .config import Config
from .gates import GateError
from .leads import STAGES, set_stage, qualify
from .secrets import SecretNotFound, SecretStore

SHEETS = "https://sheets.googleapis.com/v4/spreadsheets"
SERVICE = "socialops.google"
COLUMNS = ["lead_id", "company", "domain", "sector", "city", "state", "stage", "email", "email_source",
           "email_check", "import_source"]
LAST_COL = "K"  # last owned column
EDITABLE_STAGE_COL = COLUMNS.index("stage")
Transport = Callable[[str, str, dict | None, dict], tuple[int, dict]]


class SyncError(RuntimeError):
    pass


def default_transport(method: str, url: str, body: dict | None, headers: dict) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"content-type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read() or b"{}")
        except ValueError:
            return exc.code, {}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SyncError("network failure talking to Google Sheets") from exc


def safe_cell(value) -> str:
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


def refresh_google(store: SecretStore, client_id: str, token_url: str, transport=None) -> str:
    """Refresh the Google access token. Stores rotated tokens. Client secret comes from Keychain."""
    import urllib.parse as _p
    try:
        current = store.get(SERVICE, "refresh_token")
        secret = store.get(SERVICE, "client_secret")
    except SecretNotFound as exc:
        raise SyncError("Google not connected on this Mac (refresh token or client secret missing)") from exc
    body = _p.urlencode({"grant_type": "refresh_token", "refresh_token": current,
                         "client_id": client_id, "client_secret": secret}).encode("utf-8")
    req = urllib.request.Request(token_url, data=body, method="POST",
                                 headers={"content-type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = json.load(resp)
    except urllib.error.HTTPError as exc:
        raise SyncError(f"Google token refresh failed: HTTP {exc.code}") from None
    store.set(SERVICE, "access_token", payload["access_token"])
    if payload.get("refresh_token"):
        store.set(SERVICE, "refresh_token", payload["refresh_token"])
    return payload["access_token"]


class SheetsClient:
    def __init__(self, spreadsheet_id: str, token: str, transport: Transport = default_transport) -> None:
        self._id = spreadsheet_id
        self._token = token
        self._transport = transport

    def __repr__(self) -> str:
        return "SheetsClient(token=***)"

    def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        status, data = self._transport(method, f"{SHEETS}/{self._id}{path}", body,
                                       {"authorization": f"Bearer {self._token}"})
        if status >= 400:
            err = (data.get("error") or {}) if isinstance(data, dict) else {}
            raise SyncError(f"Sheets {method} returned HTTP {status} {str(err.get('status', ''))[:40]}")
        return data

    def read(self, tab: str) -> list[list[str]]:
        rng = urllib.parse.quote(f"{tab}!A:{LAST_COL}")
        return self._call("GET", f"/values/{rng}").get("values", [])

    def write_rows(self, tab: str, updates: list[tuple[str, list[list[str]]]]) -> None:
        if not updates:
            return
        data = [{"range": f"{tab}!{rng}", "values": vals} for rng, vals in updates]
        self._call("POST", "/values:batchUpdate", {"valueInputOption": "RAW", "data": data})


@dataclass
class SyncReport:
    pulled: list[str] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)
    pushed: int = 0
    header_written: bool = False


def _lead_row(lead: sqlite3.Row) -> list[str]:
    values = [lead["id"]] + [lead[c] for c in COLUMNS[1:]]
    return [safe_cell(v) for v in values]


def _lead_rows(conn: sqlite3.Connection, brand_key: str) -> list[sqlite3.Row]:
    cols = ", ".join(["id"] + COLUMNS[1:])
    return conn.execute(f"SELECT {cols} FROM leads WHERE brand_key = ? ORDER BY id", (brand_key,)).fetchall()


def pull_stage_edits(conn: sqlite3.Connection, rows: list[list[str]], report: SyncReport) -> None:
    """Apply stage edits typed in the sheet. Only valid, gate-respecting moves go through."""
    for row in rows[1:]:
        if not row or not row[0].strip().isdigit():
            continue
        lead_id = int(row[0])
        typed = (row[EDITABLE_STAGE_COL] if len(row) > EDITABLE_STAGE_COL else "").strip().lower()
        current = conn.execute("SELECT stage FROM leads WHERE id = ?", (lead_id,)).fetchone()
        if current is None or not typed or typed == current["stage"]:
            continue
        if typed not in STAGES:
            report.refused.append(f"lead {lead_id}: '{typed}' is not a stage")
            continue
        if typed == "qualified" and current["stage"] == "found":
            try:
                msg = qualify(conn, lead_id, "sheet-approver")  # not an approver: gate refuses
            except GateError:
                report.refused.append(f"lead {lead_id}: found -> qualified needs an approval in the app")
                continue
        else:
            msg = set_stage(conn, lead_id, typed, "crm-sheet", "stage edited in the sheet")
        if msg.startswith("moved"):
            report.pulled.append(f"lead {lead_id}: {current['stage']} -> {typed}")
        else:
            report.refused.append(f"lead {lead_id}: {msg}")


def plan_push(conn: sqlite3.Connection, brand_key: str, rows: list[list[str]], tab: str,
              report: SyncReport) -> list[tuple[str, list[list[str]]]]:
    """Compare desired rows with the sheet. Only changed or new rows are written."""
    existing = {}
    for idx, row in enumerate(rows[1:], start=2):
        if row and row[0].strip().isdigit():
            existing[int(row[0])] = (idx, row)
    updates = []
    next_row = len(rows) + 1
    for lead in _lead_rows(conn, brand_key):
        desired = _lead_row(lead)
        if lead["id"] in existing:
            idx, current = existing[lead["id"]]
            padded = (current + [""] * len(desired))[:len(desired)]
            if padded != desired:
                updates.append((f"A{idx}:{LAST_COL}{idx}", [desired]))
        else:
            updates.append((f"A{next_row}:{LAST_COL}{next_row}", [desired]))
            next_row += 1
    report.pushed = len(updates)
    return updates


def sync(conn: sqlite3.Connection, cfg: Config, brand_key: str, store: SecretStore | None, guard,
         transport: Transport = default_transport) -> SyncReport:
    report = SyncReport()
    if guard.dry_run:
        report.pushed = conn.execute("SELECT COUNT(*) FROM leads WHERE brand_key=?", (brand_key,)).fetchone()[0]
        return report
    if cfg.sheets.spreadsheet_id is None:
        raise SyncError("set [sheets] spreadsheet_id in brands.toml")
    client_id = cfg.sheets.client_id or (cfg.youtube.client_id if cfg.youtube else "")
    if not client_id or client_id.startswith("REPLACE_"):
        raise SyncError("set [sheets] client_id (or [youtube] client_id) in brands.toml")
    if store is None:
        raise SyncError("live CRM sync needs a secret store")
    token = refresh_google(store, client_id, cfg.sheets.token_url)
    client = SheetsClient(cfg.sheets.spreadsheet_id, token, transport)

    rows = client.read(cfg.sheets.tab)
    if not rows:
        client.write_rows(cfg.sheets.tab, [(f"A1:{LAST_COL}1", [COLUMNS])])
        report.header_written = True
        rows = [COLUMNS]
    pull_stage_edits(conn, rows, report)
    rows = client.read(cfg.sheets.tab)  # re-read so pushed rows reflect pulled stages
    updates = plan_push(conn, brand_key, rows, cfg.sheets.tab, report)
    client.write_rows(cfg.sheets.tab, updates)
    return report
