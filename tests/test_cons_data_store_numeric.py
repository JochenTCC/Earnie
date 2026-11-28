"""cons_data load: a cell that is no number fails loud; an empty cell stays 0.0."""
from __future__ import annotations

import pytest

from data import cons_data_store as store


def _write(tmp_path, rows: list[str]) -> str:
    path = tmp_path / "cons_data.csv"
    header = "timestamp;total_kw;baseload_kw;pv_kw;source"
    path.write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")
    return str(path)


@pytest.fixture(autouse=True)
def _no_consumers(monkeypatch):
    monkeypatch.setattr(store, "_consumer_column_ids", lambda: [])


def test_unparsable_cell_is_a_load_error(tmp_path):
    path = _write(
        tmp_path,
        [
            "2026-01-01 00:00:00;0.5;0.5;0.0;measured",
            "2026-01-01 01:00:00;1,5;0.4;0.0;measured",
        ],
    )
    with pytest.raises(ValueError, match=r"Spalte total_kw enthält 1 Wert\(e\), die keine Zahl sind"):
        store.load_cons_data(path)


def test_empty_cell_stays_zero(tmp_path):
    path = _write(
        tmp_path,
        [
            "2026-01-01 00:00:00;0.5;0.5;;measured",
            "2026-01-01 01:00:00;0.4;0.4;0.1;measured",
        ],
    )
    df = store.load_cons_data(path)
    assert df["pv_kw"].tolist() == [0.0, 0.1]
