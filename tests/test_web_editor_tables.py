"""Tables, tabs, dates and price curves of the editor pages (``ui/web/editor/tables.py``, ``altair.py``)."""
from __future__ import annotations

from datetime import date, time

import pandas as pd
import pytest

from tests.test_web_editor import Page, _nodes, st
from ui.web.editor import altair as web_altair

FRAME = pd.DataFrame(
    {"label": ["Fix", "Spot"], "cent": [24.5, None], "since": [date(2026, 1, 1), None], "count": [3, 4]},
    index=["own:fix", "own:spot"],
)


def _node(form: Page, kind: str) -> dict:
    return next(node for node in _nodes(form.tree) if node["t"] == kind)


# --- st.dataframe ----------------------------------------------------------------------------


def _table_page(seen: list, frame=FRAME):
    def page():
        config = {
            "cent": st.column_config.NumberColumn("ct/kWh", format="localized"),
            "since": st.column_config.DateColumn("Seit", format="localized"),
        }
        event = st.dataframe(
            frame, hide_index=True, column_order=["label", "cent", "since", "count"], column_config=config,
            placeholder="–", on_select="rerun", selection_mode="multi-row", key="table",
            selection_default={"selection": {"rows": [1], "columns": []}},
        )
        seen.append(event.selection.rows)

    return page


def test_table_sends_plain_rows_and_returns_the_ticked_ones():
    seen: list = []
    form = Page(_table_page(seen))
    table = _node(form, "table")
    assert table["rows"] == [["Fix", 24.5, "2026-01-01", 3], ["Spot", None, None, 4]]
    assert [(c["label"], c["kind"]) for c in table["columns"]] == [
        ("label", "text"), ("ct/kWh", "number"), ("Seit", "date"), ("count", "number"),
    ]
    assert table["value"] == [1] and seen == [[1]]  # selection_default
    form.run(table=[1, 0])
    form.run()
    assert seen[1:] == [[0, 1], [0, 1]]


def test_a_tick_on_a_row_that_is_gone_does_not_count():
    seen: list = []
    form = Page(_table_page(seen)).run(table=[0, 1, 7])
    assert seen[-1] == [0, 1]
    form.page = _table_page(seen, FRAME.iloc[:1])
    assert form.run().value("table") == [0]
    assert seen[-1] == [0]


def test_two_tables_without_a_key_and_without_selection_can_differ():
    def page():
        st.dataframe([{"a": 1}], hide_index=True)
        st.dataframe([{"b": "x"}], hide_index=True)

    assert [n["rows"] for n in _nodes(Page(page).tree) if n["t"] == "table"] == [[[1]], [["x"]]]


@pytest.mark.parametrize("given", [{}, {"hide_index": True, "selection_mode": "single-row"}, {"hide_index": True, "height": 3}])
def test_what_a_table_does_not_cover_is_refused(given):
    failed = Page(lambda: st.dataframe(FRAME, **given)).tree[-1]
    assert failed["failed"] and failed["text"].startswith(("NotImplementedError", "TypeError"))


# --- st.data_editor --------------------------------------------------------------------------


def _rates_page(seen: list):
    def page():
        rates = st.session_state.setdefault("rates", [(2026, 1, 7.15)])
        frame = pd.DataFrame(rates, columns=["year", "month", "cent"]).astype({"year": "int64", "month": "int64", "cent": "float64"})
        edited = st.data_editor(
            frame, num_rows="dynamic", hide_index=True, key="grid",
            column_config={"cent": st.column_config.NumberColumn(format="localized")},
        )
        seen.append(edited)
        # As Earnie-TarEd: the complete rows are the input of the next run.
        st.session_state["rates"] = [tuple(row) for row in edited.dropna().itertuples(index=False, name=None)]

    return page


def test_edited_rows_come_back_with_the_types_of_the_table():
    seen: list = []
    form = Page(_rates_page(seen)).run(grid=[[2026, 1, 8], [2026, 2, 9.25]])
    assert seen[-1].to_dict("list") == {"year": [2026, 2026], "month": [1, 2], "cent": [8.0, 9.25]}
    assert list(seen[-1].dtypes.astype(str)) == ["int64", "int64", "float64"]
    assert form.run(grid=[]).session.state["rates"] == []
    assert seen[-1].empty


def test_an_unfinished_row_stays_in_the_table_and_is_not_in_the_data_yet():
    form = Page(_rates_page([])).run(grid=[[2026, 1, 7.15], [2026, None, None]])
    assert form.session.state["rates"] == [(2026, 1, 7.15)]
    assert form.run().value("grid") == [[2026, 1, 7.15], [2026, None, None]]
    assert form.run(grid=[[2026, 1, 7.15], [2026, 2, 8.0]]).session.state["rates"] == [(2026, 1, 7.15), (2026, 2, 8.0)]


def test_an_untouched_table_follows_the_page():
    form = Page(_rates_page([]))
    form.session.state["rates"] = [(2025, 12, 5.0)]
    assert form.run().value("grid") == [[2025, 12, 5.0]]


@pytest.mark.parametrize("raw", ["x", [[2026, 1]], [[2026, 1.5, 7.0]], [[2026, "1", 7.0]], [[2026, True, 7.0]]])
def test_a_cell_of_the_wrong_kind_is_refused(raw):
    form = Page(_rates_page([])).run(grid=raw)
    assert form.tree[-1]["failed"] and ("erwartet" in form.tree[-1]["text"] or "ungültig" in form.tree[-1]["text"])


# --- date, time, long text, tabs -------------------------------------------------------------


def test_date_and_time_are_iso_text_in_the_browser():
    def page():
        st.session_state["seen"] = (
            st.date_input("Tag", value=date(2026, 5, 1), max_value=date(2026, 12, 31), key="day"),
            st.time_input("Uhrzeit", value=time(12, 0), step=900, key="time"),
        )

    form = Page(page)
    assert (form.value("day"), form.value("time"), _node(form, "time")["step"]) == ("2026-05-01", "12:00", 900)
    assert form.run(day="2026-07-02", time="06:15").session.state["seen"] == (date(2026, 7, 2), time(6, 15))
    # Outside the limits or empty: the default, as in Streamlit.
    assert form.run(day="2027-01-01", time=None).session.state["seen"] == (date(2026, 5, 1), time(12, 0))
    assert "Datum erwartet" in form.run(day="morgen").tree[-1]["text"]


def test_text_area_and_tabs():
    def page():
        first, second = st.tabs(["Bezug", "Einspeisung"])
        first.write("eins")
        with second:
            st.session_state["note"] = st.text_area("Notiz", "alt", key="note_field")

    form = Page(page).run(note_field="a\nb")
    assert form.session.state["note"] == "a\nb"
    tabs = _node(form, "tabs")["c"]
    assert [(tab["label"], [node["t"] for node in tab["c"]]) for tab in tabs] == [
        ("Bezug", ["markdown"]), ("Einspeisung", ["textarea"]),
    ]


# --- price curves ----------------------------------------------------------------------------


def _curves(alt):
    """The chart of the tariff overview (``tared.ui.overview``)."""
    frame = pd.DataFrame(
        [{"hour": hour, "cent": cent, "tariff": name} for name, cent in (("Spot", 9.5), ("Fix", 24.0)) for hour in (0.0, 0.25, 23.75)]
    )
    return (
        alt.Chart(frame)
        .mark_line(interpolate="step-after")
        .encode(
            x=alt.X("hour:Q", title="Stunde", scale=alt.Scale(domain=[0, 24])),
            y=alt.Y("cent:Q", title="ct/kWh"),
            color=alt.Color("tariff:N", title=None, sort=["Fix", "Spot"], scale=alt.Scale(scheme="tableau10")),
            tooltip=["tariff", "hour", "cent"],
        )
    )


def test_curves_have_the_data_of_the_real_altair_chart():
    altair = pytest.importorskip("altair")
    spec = _curves(altair).to_dict()
    figure = _curves(web_altair).figure()
    rows = next(iter(spec["datasets"].values()))
    names = spec["encoding"]["color"]["sort"]
    assert [trace.name for trace in figure.data] == names
    for trace in figure.data:
        own = [row for row in rows if row["tariff"] == trace.name]
        assert (trace.x, trace.y) == ([row["hour"] for row in own], [row["cent"] for row in own])
        assert trace.line.shape == "hv"  # step-after
    assert figure.layout.xaxis.range == spec["encoding"]["x"]["scale"]["domain"]
    assert figure.layout.xaxis.title.text == spec["encoding"]["x"]["title"]
    assert figure.layout.yaxis.title.text == spec["encoding"]["y"]["title"]
    assert len({trace.line.color for trace in figure.data}) == 2


def test_the_page_gets_the_curves_with_the_separators_of_the_viewer():
    form = Page(lambda: st.altair_chart(_curves(web_altair), width="stretch"))
    chart = _node(form, "chart")["chart"]
    assert [trace["name"] for trace in chart["data"]] == ["Fix", "Spot"]
    assert len(chart["layout"]["separators"]) == 2


def test_chart_forms_that_are_not_covered_are_refused():
    with pytest.raises(NotImplementedError, match="interpolate"):
        web_altair.Chart(FRAME).mark_line(interpolate="basis")
    with pytest.raises(NotImplementedError, match="types"):
        web_altair.X("since:T")
    with pytest.raises(AttributeError):
        web_altair.Chart(FRAME).mark_bar()
    with pytest.raises(ValueError, match="missing in sort"):
        web_altair.Chart(FRAME).mark_line().encode(
            x=web_altair.X("count:Q"), y=web_altair.Y("cent:Q"), color=web_altair.Color("label:N", sort=["Fix"]),
            tooltip=["label", "count", "cent"],
        ).figure()
