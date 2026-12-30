"""Google Sheet access through a service account.

The Sheet is the human interface: people type a company name (website optional),
the pipeline fills the rest. Columns are found by header name, so their order can change.
Writes are batched (one API call per run step) to stay far below the Sheets quota.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Protocol

INPUT_COLS = ["company", "website"]
OUTPUT_COLS = [
    "status",
    "fit",
    "confidence",
    "scores",
    "likely_data_assets",
    "why",
    "evidence",
    "follow_up_question",
    "contact_role",
    "what_changed",
    "last_run",
    "row_id",
]
ALL_COLS = INPUT_COLS + OUTPUT_COLS

# Rows with these statuses (or no status) are picked up by the next run.
PICKUP_STATUSES = {"", "queued", "rerun", "error", "pending_llm", "running"}


@dataclass
class SheetRow:
    row_number: int  # 1-based, as in the Sheet
    values: dict[str, str] = field(default_factory=dict)

    @property
    def company(self) -> str:
        return self.values.get("company", "").strip()

    @property
    def website(self) -> str:
        return self.values.get("website", "").strip()

    @property
    def row_id(self) -> str:
        return self.values.get("row_id", "").strip()

    @property
    def status(self) -> str:
        return self.values.get("status", "").strip().lower()


class SheetLike(Protocol):
    def read_rows(self) -> list[SheetRow]: ...
    def write_rows(self, updates: dict[int, dict[str, str]]) -> None: ...


def _col_letter(idx: int) -> str:
    s = ""
    idx += 1
    while idx:
        idx, r = divmod(idx - 1, 26)
        s = chr(65 + r) + s
    return s


class GoogleSheet:
    def __init__(self, sheet_id: str, tab: str, sa_info: dict):
        import gspread

        gc = gspread.service_account_from_dict(sa_info)
        sh = gc.open_by_key(sheet_id)
        try:
            self.ws = sh.worksheet(tab)
        except gspread.WorksheetNotFound:
            self.ws = sh.sheet1
        self._headers: list[str] = []

    def _ensure_headers(self) -> list[str]:
        headers = [h.strip().lower() for h in self.ws.row_values(1)]
        missing = [c for c in ALL_COLS if c not in headers]
        if missing:
            headers = headers + missing
            self.ws.update(range_name="A1", values=[headers])
        self._headers = headers
        return headers

    def read_rows(self) -> list[SheetRow]:
        headers = self._ensure_headers()
        values = self.ws.get_all_values()
        rows = []
        for i, raw in enumerate(values[1:], start=2):
            cells = {h: (raw[j] if j < len(raw) else "") for j, h in enumerate(headers)}
            if any(v.strip() for v in cells.values()):
                rows.append(SheetRow(row_number=i, values=cells))
        return rows

    def write_rows(self, updates: dict[int, dict[str, str]]) -> None:
        if not updates:
            return
        headers = self._headers or self._ensure_headers()
        data = []
        for row_number, cols in updates.items():
            for col, val in cols.items():
                if col not in headers:
                    continue
                cell = f"{_col_letter(headers.index(col))}{row_number}"
                data.append({"range": cell, "values": [[val]]})
        self.ws.batch_update(data, value_input_option="RAW")


class MemorySheet:
    """In-memory stand-in used by tests and the eval script."""

    def __init__(self, rows: list[dict[str, str]]):
        self.rows = [SheetRow(row_number=i + 2, values={c: r.get(c, "") for c in ALL_COLS}) for i, r in enumerate(rows)]
        self.write_calls = 0

    def read_rows(self) -> list[SheetRow]:
        return [SheetRow(r.row_number, dict(r.values)) for r in self.rows]

    def write_rows(self, updates: dict[int, dict[str, str]]) -> None:
        self.write_calls += 1
        for r in self.rows:
            if r.row_number in updates:
                r.values.update(updates[r.row_number])


def new_row_id() -> str:
    return uuid.uuid4().hex[:10]


def open_sheet() -> SheetLike:
    from app.config import settings

    return GoogleSheet(settings.sheet_id, settings.sheet_tab, settings.service_account_info())
