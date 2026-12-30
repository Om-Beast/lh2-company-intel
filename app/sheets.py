"""Google Sheet access through a service account.

The Sheet is the human interface: people type a company name (website optional),
the pipeline fills the rest. Columns are found by header name, so their order can change.
Each verdict is written as soon as it is ready, to the row's current position.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Protocol

from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

log = logging.getLogger("sheets")

INPUT_COLS = ["company", "website"]
OUTPUT_COLS = [
    "status",
    "fit",
    "confidence",
    "why",
    "data_type",
    "likely_data_assets",
    "follow_up_question",
    "contact_role",
    "evidence",
    "gaps",
    "scores",
    "what_changed",
    "last_run",
    "row_id",
    "input_hash",
]
ALL_COLS = INPUT_COLS + OUTPUT_COLS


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
    def append(self, company: str, website: str) -> str: ...


def write_by_id(sheet: SheetLike, row: SheetRow, cols: dict[str, str]) -> bool:
    """Write a result to wherever the row is NOW. People sort, insert and edit while a run is busy, so the
    row number read at the start can point at another company by the time the verdict is ready."""
    for r in sheet.read_rows():
        if r.row_id == row.row_id:
            if (r.company, r.website) != (row.company, row.website):
                sheet.write_rows({r.row_number: {"status": "queued"}})  # edited meanwhile: judge the new input
                return False
            sheet.write_rows({r.row_number: cols})
            return True
    return False  # row was deleted


def _col_letter(idx: int) -> str:
    s = ""
    idx += 1
    while idx:
        idx, r = divmod(idx - 1, 26)
        s = chr(65 + r) + s
    return s


def _retry(fn):
    """Sheets allows 60 reads and 60 writes a minute; back off on 429 and 5xx."""
    import gspread

    def transient(e: BaseException) -> bool:
        return isinstance(e, gspread.exceptions.APIError) and e.response.status_code in (429, 500, 502, 503)

    return retry(retry=retry_if_exception(transient), stop=stop_after_attempt(6), wait=wait_exponential(min=2, max=30),
                 reraise=True)(fn)


class GoogleSheet:
    def __init__(self, ws):
        self.ws = ws
        self._headers: list[str] = []

    @classmethod
    def open(cls, sheet_id: str, tab: str, sa_info: dict) -> GoogleSheet:
        import gspread

        sh = _retry(gspread.service_account_from_dict(sa_info).open_by_key)(sheet_id)
        try:
            return cls(sh.worksheet(tab))
        except gspread.WorksheetNotFound:
            return cls(sh.sheet1)

    def _read(self) -> list[list[str]]:
        values = _retry(self.ws.get_all_values)()
        headers = [h.strip().lower() for h in (values[0] if values else [])]
        while headers and not headers[-1]:
            headers.pop()
        if missing := [c for c in ALL_COLS if c not in headers]:
            headers += missing
            _retry(self.ws.update)(range_name="A1", values=[headers])
            self._style(headers)
        self._headers = headers
        return values[1:]

    def read_rows(self) -> list[SheetRow]:
        rows = []
        for i, raw in enumerate(self._read(), start=2):
            cells = {h: (raw[j] if j < len(raw) else "") for j, h in enumerate(self._headers)}
            if any(v.strip() for v in cells.values()):
                rows.append(SheetRow(row_number=i, values=cells))
        return rows

    def write_rows(self, updates: dict[int, dict[str, str]]) -> None:
        if not updates:
            return
        if not self._headers:
            self._read()
        data = [
            {"range": f"{_col_letter(self._headers.index(col))}{n}", "values": [[val]]}
            for n, cols in updates.items() for col, val in cols.items() if col in self._headers
        ]
        # RAW: text from the web is never run as a formula
        _retry(self.ws.batch_update)(data, value_input_option="RAW")

    def append(self, company: str, website: str) -> str:
        if not self._headers:
            self._read()
        rid = new_row_id()
        cells = {"company": company, "website": website, "status": "queued", "row_id": rid}
        _retry(self.ws.append_row)([cells.get(h, "") for h in self._headers], value_input_option="RAW", insert_data_option="INSERT_ROWS",
                                   table_range="A1")  # INSERT_ROWS: never write over rows below a blank line
        return rid

    def _style(self, headers: list[str]) -> None:
        """Runs once, when the columns are created. Cosmetic, so a failure here is ignored."""
        try:
            sid, widths = self.ws.id, {"why": 320, "evidence": 420, "likely_data_assets": 260, "follow_up_question": 280, "gaps": 240}
            grid = {"sheetId": sid, "startRowIndex": 1}
            fit = {**grid, "startColumnIndex": headers.index("fit"), "endColumnIndex": headers.index("fit") + 1}
            colours = {"strong": (0.80, 0.93, 0.85), "moderate": (0.99, 0.92, 0.76), "weak": (0.97, 0.84, 0.82), "unknown": (0.90, 0.92, 0.93)}
            reqs: list[dict] = [
                {"updateSheetProperties": {"properties": {"sheetId": sid, "gridProperties": {"frozenRowCount": 1}},
                                           "fields": "gridProperties.frozenRowCount"}},
                {"repeatCell": {"range": {"sheetId": sid, "endRowIndex": 1}, "fields": "userEnteredFormat.textFormat.bold",
                                "cell": {"userEnteredFormat": {"textFormat": {"bold": True}}}}},
                {"repeatCell": {"range": grid, "fields": "userEnteredFormat(wrapStrategy,verticalAlignment)",
                                "cell": {"userEnteredFormat": {"wrapStrategy": "WRAP", "verticalAlignment": "TOP"}}}},
            ]
            for col, px in widths.items():
                i = headers.index(col)
                reqs.append({"updateDimensionProperties": {
                    "range": {"sheetId": sid, "dimension": "COLUMNS", "startIndex": i, "endIndex": i + 1},
                    "properties": {"pixelSize": px}, "fields": "pixelSize"}})
            for col in ("row_id", "input_hash"):
                i = headers.index(col)
                reqs.append({"updateDimensionProperties": {
                    "range": {"sheetId": sid, "dimension": "COLUMNS", "startIndex": i, "endIndex": i + 1},
                    "properties": {"hiddenByUser": True}, "fields": "hiddenByUser"}})
            for word, (r, g, b) in colours.items():
                reqs.append({"addConditionalFormatRule": {"index": 0, "rule": {"ranges": [fit], "booleanRule": {
                    "condition": {"type": "TEXT_EQ", "values": [{"userEnteredValue": word}]},
                    "format": {"backgroundColor": {"red": r, "green": g, "blue": b}}}}}})
            self.ws.spreadsheet.batch_update({"requests": reqs})
        except Exception:  # noqa: BLE001
            log.warning("could not style the sheet", exc_info=True)


class MemorySheet:
    """In-memory stand-in for tests and the eval."""

    def __init__(self, rows: list[dict[str, str]]):
        self.rows = [SheetRow(row_number=i + 2, values={c: r.get(c, "") for c in ALL_COLS}) for i, r in enumerate(rows)]

    def read_rows(self) -> list[SheetRow]:
        return [SheetRow(r.row_number, dict(r.values)) for r in self.rows if any(v.strip() for v in r.values.values())]

    def write_rows(self, updates: dict[int, dict[str, str]]) -> None:
        for r in self.rows:
            if r.row_number in updates:
                r.values.update(updates[r.row_number])

    def append(self, company: str, website: str) -> str:
        rid = new_row_id()
        cells = dict.fromkeys(ALL_COLS, "") | {"company": company, "website": website, "status": "queued", "row_id": rid}
        self.rows.append(SheetRow(len(self.rows) + 2, cells))
        return rid


def new_row_id() -> str:
    return uuid.uuid4().hex[:10]


def open_sheet() -> SheetLike:
    from app.config import settings

    return GoogleSheet.open(settings.sheet_id, settings.sheet_tab, settings.service_account_info())
