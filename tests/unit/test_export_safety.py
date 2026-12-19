import copy
import csv

import pytest

from services.export_service import ExportService


@pytest.mark.parametrize(
    "prefix",
    ["=", "+", "-", "@", "\t=", "\r+", "\n@", " \t=", "\ufeff=", "\u3000=", "\x00@", "\x7f+"],
)
def test_csv_formula_prefixes_in_every_text_column(tmp_path, prefix):
    fields = ["timestamp", "url", "model", "status", "pattern", "title_tag", "description"]
    value = prefix + "SUM(1,2)"
    history = [dict.fromkeys(fields, value)]
    original = copy.deepcopy(history)
    path = tmp_path / "results.csv"
    ExportService.export_history_to_csv(str(path), history)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        row = list(csv.reader(stream))[1]
    assert [row[i] for i in (0, 1, 2, 3, 4, 5, 7)] == ["'" + value] * 7
    assert row[6] == row[8] == str(len(value))
    assert history == original


@pytest.mark.parametrize(
    "value",
    ["日本語の説明", 'English, with "quotes"\nand a newline', "", "https://example.com/?a=1"],
)
def test_ordinary_csv_text_is_unchanged(value):
    assert ExportService.spreadsheet_text(value) == value
