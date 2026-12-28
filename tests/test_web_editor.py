"""The replacement for Streamlit that runs the editor pages of the web UI, and its process."""
from __future__ import annotations

import gzip
import http.client
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from ui.web.editor import client, runtime, worker
from ui.web.editor.runtime import Session, UploadedFile
from ui.web.server import WRITE_HEADER, WebServer

ROOT = Path(__file__).resolve().parents[1]
st = runtime.streamlit_module()
CONFIG_FILES = {
    "EARNIE_CONFIG_PATH": "config.json",
    "EARNIE_TARIFFS_PATH": "tariffs.json",
    "EARNIE_HOUSE_PROFILES_PATH": "house_profiles.json",
    "EARNIE_BACKTESTING_SCENARIOS_PATH": "backtesting_scenarios.json",
    "EARNIE_COMPONENTS_PATH": "components.json",
    "EARNIE_GRID_FEES_PATH": "grid_fees.json",
}


def _nodes(tree):
    for node in tree:
        yield node
        yield from _nodes(node.get("c", []))


class Page:
    def __init__(self, page) -> None:
        self.page, self.session, self.tree = page, Session(), []
        self.run()

    def run(self, **changes) -> "Page":
        """``changes``: key of the widget -> what the browser sends."""
        ids = {node["id"].rpartition(":key:")[2]: node["id"] for node in _nodes(self.tree) if "id" in node}
        self.tree = runtime.render(self.page, self.session, {ids[key]: raw for key, raw in changes.items()})
        return self

    def value(self, key: str):
        return next(n["value"] for n in _nodes(self.tree) if n.get("id", "").endswith(f":key:{key}"))

    def texts(self) -> list[str]:
        return [node["text"] for node in _nodes(self.tree) if "text" in node]


# --- session values ------------------------------------------------------------------------


def test_a_widget_that_is_not_drawn_loses_its_value_and_a_written_value_stays():
    def page():
        st.session_state.setdefault("note", "bleibt")
        if st.checkbox("mehr", key="more"):
            st.text_input("Name", "leer", key="name")

    form = Page(page).run(more=True)
    assert form.run(name="Erna").value("name") == "Erna"
    form.run(more=False).run(more=True)
    assert form.value("name") == "leer"
    assert form.session.state["note"] == "bleibt"


def test_values_survive_a_run_that_rerun_ended_early():
    def page():
        if st.button("Noch einmal", key="again"):
            st.rerun()
        st.text_input("Name", key="name")

    assert Page(page).run(name="Erna").run(again=True).value("name") == "Erna"


def test_switch_page_names_the_next_page_and_keeps_the_values():
    def page():
        st.text_input("Name", key="name")
        if st.button("Weiter", key="go"):
            st.session_state["request"] = "Tarif"
            st.switch_page("tariffs")

    form = Page(page).run(name="Erna").run(go=True)
    assert form.session.go == "tariffs"
    assert (form.session.state["request"], form.session.state["name"]) == ("Tarif", "Erna")
    form.session.go = None
    assert form.run().session.go is None  # the button counts once


def test_a_dialog_is_a_card_on_the_page():
    def page():
        @st.dialog("Nutzungsstatistik")
        def ask():
            st.session_state["answer"] = st.button("Zustimmen", key="yes")

        ask()

    form = Page(page)
    assert "Nutzungsstatistik" in form.texts()
    assert form.run(yes=True).session.state["answer"] is True


def test_a_button_is_true_for_one_run_and_its_callback_comes_first():
    seen = []

    def page():
        seen.append(st.button("Los", key="go", on_click=lambda who: seen.append(who), args=("callback",)))

    form = Page(page)
    form.run(go=True)
    form.run()
    assert seen == [False, "callback", True, False]


def test_a_drawn_widget_cannot_be_set_any_more():
    def page():
        st.text_input("Name", key="name")
        st.session_state["name"] = "zu spät"

    assert "cannot be modified" in Page(page).texts()[0]


def test_two_widgets_with_the_same_key_are_an_error():
    def page():
        st.text_input("A", key="name")
        st.text_input("B", key="name")

    assert "same identity" in Page(page).texts()[0]


# --- widgets ---------------------------------------------------------------------------------


def test_a_number_outside_new_limits_falls_back_to_the_default():
    def page():
        limit = 5.0 if st.checkbox("eng", key="tight") else 100.0
        st.number_input("Leistung", 0.0, limit, 1.0, key="power")

    form = Page(page).run(power=50)
    assert form.value("power") == 50.0 and isinstance(form.value("power"), float)
    assert form.run(tight=True).value("power") == 1.0


@pytest.mark.parametrize("raw", [-1, 101])
def test_a_number_outside_the_limits_is_not_taken_over(raw):
    form = Page(lambda: st.number_input("Leistung", 0, 100, 7, key="power"))
    assert form.run(power=raw).value("power") == 7


def test_a_choice_that_is_no_option_any_more_is_reset_and_none_leaves_it_empty():
    def page():
        st.selectbox("Gerät", ["a"] if st.checkbox("weniger", key="less") else ["a", "b"], format_func=str.upper, key="pick")
        st.session_state.setdefault("hour", None)
        st.selectbox("Stunde", [1, 2], key="hour")

    form = Page(page).run(pick="B")
    assert (form.value("pick"), form.session.state["pick"], form.value("hour")) == ("B", "b", None)
    form.run(less=True)
    assert (form.value("pick"), form.session.state["pick"]) == ("A", "a")


def test_multiselect_keeps_only_present_options():
    def page():
        st.multiselect("Geräte", ["a"] if st.checkbox("weniger", key="less") else ["a", "b"], key="picks")

    form = Page(page).run(picks=["a", "b"])
    assert form.value("picks") == ["a", "b"]
    assert form.run(less=True).value("picks") == ["a"]


def test_an_expander_can_report_whether_it_is_open():
    def page():
        box = st.expander("Mehr", key="box", on_change="rerun")
        box.caption(str(box.open))

    assert Page(page).run(box=True).texts() == ["True"]


def test_an_uploaded_file_reaches_the_page_and_a_wrong_type_does_not():
    def page():
        file = st.file_uploader("CSV", type=["csv"], key="csv")
        st.caption("nichts" if file is None else file.getvalue().decode())

    form = Page(page)
    for name in ("a.csv", "a.exe"):
        form.session.files[name] = UploadedFile(name, b"inhalt")
    assert form.run(csv="a.csv").texts() == ["inhalt"]
    assert "Nur Dateien vom Typ csv" in form.run(csv="a.exe").texts()[0]


def test_a_component_calls_back_for_the_value_that_was_sent():
    """The map of the setup assistant: no default, the value arrives with the first click."""
    seen = []
    mount = st.components.v2.component("test_map", html="", js="")

    def page():
        value = mount(key="map", data=1, on_position_change=lambda: seen.append(st.session_state["map"]["position"]),
                      on_zoom_change=lambda: seen.append("zoom"))
        st.caption(str(value.position))

    form = Page(page)
    assert form.texts() == ["None"]
    assert form.run(map={"position": {"lat": 47}}).texts() == ["{'lat': 47}"]
    assert seen == [{"lat": 47}]
    assert "ungültige Eingabe" in form.run(map={"other": 1}).texts()[0]


# --- what is not covered fails loudly --------------------------------------------------------


@pytest.mark.parametrize("call", [
    lambda: st.dataframe([]),
    lambda: st.text_input("Passwort", type="password"),
    lambda: st.sidebar.caption("x"),
    lambda: st.markdown("<b>x</b>", unsafe_allow_html=True),
    lambda: st.fragment(lambda: None, run_every=5),
])
def test_an_uncovered_call_is_an_error_on_the_page(call):
    (node,) = Page(call).tree
    assert node["failed"] and node["kind"] == "error"


def test_an_endless_rerun_stops():
    with pytest.raises(RuntimeError, match="runs in a row"):
        Page(st.rerun)


def test_stop_ends_the_page_with_what_was_drawn():
    def page():
        st.caption("da")
        st.stop()

    assert Page(page).texts() == ["da"]


# --- the process -----------------------------------------------------------------------------


@pytest.fixture
def editor(monkeypatch, tmp_path):
    config_dir = tmp_path / "config"
    shutil.copytree(ROOT / "tests/fixtures/backtesting", config_dir)
    for name, file in CONFIG_FILES.items():
        monkeypatch.setenv(name, str(config_dir / file))
    process = client.EditorProcess()
    monkeypatch.setattr(client, "editor", process)
    yield process
    process.stop()


def _ask(window: str = "fenster-1", changes: dict | None = None) -> dict:
    body = {"page": "house_config", "window": window, "changes": changes or {}}
    return json.loads(gzip.decompress(client.run(json.dumps(body).encode(), {})))


def test_the_page_runs_in_its_own_process_and_a_killed_one_is_replaced(editor):
    answer = _ask()
    assert any(node.get("text") == "🏠 Hauskonfigurator" for node in _nodes(answer["tree"]))
    assert not any(node.get("failed") for node in _nodes(answer["tree"]))
    assert "ui.pages.page_house_config" not in sys.modules or editor.pid != os.getpid()

    first = editor.pid
    os.kill(first, signal.SIGTERM)
    editor._process.wait(timeout=10)
    lost = _ask(changes={"weg": 1})
    assert lost["lost"] is True and editor.pid != first  # the browser says that the input is lost
    with pytest.raises(ValueError, match="Sitzung ist abgelaufen"):
        client.store_file(b'{"window": "ein-anderes", "name": "a.csv"}\nx')
    script = client.component("earnie_horizon_bars", "js")
    assert "export default function" in script


def _stand_in(code: str) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-c", f"import sys; from ui.web.editor.worker import read_frame, write_frame; {code}"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=ROOT,
    )


def test_the_process_ends_when_nobody_edits():
    process = client.EditorProcess(idle_sec=0.05)
    running = process._process = _stand_in(
        "read_frame(sys.stdin.buffer); write_frame(sys.stdout.buffer, {'result': 7, 'log': []}); sys.stdin.read()"
    )
    assert process.ask({}) == 7
    assert running.wait(timeout=10) == 0
    process.stop()
    assert process.pid is None


def test_a_process_that_does_not_answer_is_ended(monkeypatch):
    monkeypatch.setattr(client, "RUN_LIMIT_SEC", 0.5)
    process = client.EditorProcess()
    process._process = _stand_in("import time; time.sleep(60)")
    with pytest.raises(ValueError, match="abgebrochen"):
        process.ask({})
    assert process.pid is None
    process.stop()


def test_the_worker_loads_neither_streamlit_nor_plotly():
    code = (
        "import sys, importlib; from ui.web.editor import worker; worker._prepare();"
        "[importlib.import_module(page) for page in worker.PAGES.values()];"
        "from ui.web.editor.runtime import _Module;"
        "assert isinstance(sys.modules['streamlit'], _Module);"
        "bad = [name for name in sys.modules if name.startswith(('streamlit.', 'plotly.'))];"
        "assert not bad, bad"
    )
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize(("body", "message"), [
    ({"page": "os", "window": "fenster-1"}, "Unbekannte Seite"),
    ({"page": "house_config", "window": "x"}, "Kennung"),
    ({"page": "house_config", "window": "fenster-1", "changes": []}, "Ungültige"),
])
def test_wrong_requests_start_no_process(editor, body, message):
    with pytest.raises(ValueError, match=message):
        client.run(json.dumps(body).encode(), {})
    assert editor.pid is None


def test_pages_of_the_worker_are_known_to_the_browser():
    script = (ROOT / "ui/web/static/editor.js").read_text(encoding="utf-8")
    for page in worker.PAGES:
        assert f"'{page}'" in script


def test_the_server_refuses_a_run_without_the_header_and_serves_components(monkeypatch):
    monkeypatch.setattr(client, "run", lambda raw, headers: gzip.compress(b'{"tree":[]}'))
    monkeypatch.setattr(client, "component", lambda name, part: f"{name}.{part}")
    server = WebServer(0, "127.0.0.1")
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def ask(method: str, path: str, headers: dict | None = None):
        connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
        connection.request(method, path, body=b"{}" if method == "POST" else None, headers=headers or {})
        answer = connection.getresponse()
        return answer.status, answer.getheader("Content-Type"), gzip.decompress(answer.read())

    try:
        assert ask("POST", "/api/editor/run")[0] == 403
        assert ask("POST", "/api/editor/run", {WRITE_HEADER: "1"})[2] == b'{"tree":[]}'
        assert ask("GET", "/api/editor/component?name=x&part=js") == (200, "text/javascript; charset=utf-8", b"x.js")
        assert ask("GET", "/api/editor/component?name=x&part=py")[0] == 404
    finally:
        server.shutdown()
        server.server_close()


def test_the_legend_below_a_chart_is_its_own_element():
    form = Page(lambda: st.chart_legend([("Mit Earnie", "#e47e25")]))
    assert form.tree[0]["entries"] == [["Mit Earnie", "#e47e25"]]
