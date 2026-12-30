"""The Google client against a fake worksheet that behaves like a grid of cells."""

import re

from app.sheets import ALL_COLS, GoogleSheet, write_by_id


class FakeWorksheet:
    id = 0

    def __init__(self, grid):
        self.grid = grid

    def get_all_values(self):
        return [list(r) for r in self.grid]

    def update(self, range_name, values):
        assert range_name == "A1"
        self.grid[:1] = [list(values[0])]

    def batch_update(self, data, value_input_option):
        assert value_input_option == "RAW"
        for d in data:
            letters, n = re.fullmatch(r"([A-Z]+)(\d+)", d["range"]).groups()
            col = 0
            for ch in letters:
                col = col * 26 + ord(ch) - 64
            r = self.grid[int(n) - 1]
            r += [""] * (col - len(r))
            r[col - 1] = d["values"][0][0]

    def append_row(self, values, value_input_option, insert_data_option, table_range):
        assert insert_data_option == "INSERT_ROWS"
        self.grid.append(list(values))


def cell(ws, row, col):
    r, i = ws.grid[row], ws.grid[0].index(col)
    return r[i] if i < len(r) else ""


def test_adds_missing_columns_and_keeps_the_users_own():
    ws = FakeWorksheet([["Company", "Owner", "Website"], ["Acme", "Riya", "acme.com"]])
    rows = GoogleSheet(ws).read_rows()
    assert ws.grid[0][:3] == ["company", "owner", "website"] and set(ALL_COLS) <= set(ws.grid[0])
    assert (rows[0].company, rows[0].website) == ("Acme", "acme.com")


def test_empty_sheet_gets_headers():
    ws = FakeWorksheet([[]])
    assert GoogleSheet(ws).read_rows() == [] and ws.grid[0] == ALL_COLS


def test_result_follows_the_row_when_the_sheet_is_reordered():
    ws = FakeWorksheet([["company", "website"], ["Acme", "acme.com"], ["Zeta", "zeta.in"]])
    gs = GoogleSheet(ws)
    acme, zeta = gs.read_rows()
    acme.values["row_id"], zeta.values["row_id"] = "a", "z"
    gs.write_rows({2: {"row_id": "a"}, 3: {"row_id": "z"}})
    ws.grid[1], ws.grid[2] = ws.grid[2], ws.grid[1]
    assert write_by_id(gs, acme, {"fit": "strong"})
    assert cell(ws, 2, "company") == "Acme" and cell(ws, 2, "fit") == "strong" and cell(ws, 1, "fit") == ""


def test_edited_or_deleted_rows_do_not_get_the_old_verdict():
    ws = FakeWorksheet([["company", "website"], ["Acme", "acme.com"]])
    gs = GoogleSheet(ws)
    row = gs.read_rows()[0]
    row.values["row_id"] = "a"
    gs.write_rows({2: {"row_id": "a"}})
    ws.grid[1][0] = "Other Co"
    assert not write_by_id(gs, row, {"fit": "strong"}) and cell(ws, 1, "status") == "queued" and cell(ws, 1, "fit") == ""
    del ws.grid[1]
    assert not write_by_id(gs, row, {"fit": "strong"})


def test_append_puts_values_under_the_right_headers():
    ws = FakeWorksheet([["website", "company"]])
    rid = GoogleSheet(ws).append("Acme", "acme.com")
    assert cell(ws, 1, "company") == "Acme" and cell(ws, 1, "row_id") == rid and cell(ws, 1, "status") == "queued"
