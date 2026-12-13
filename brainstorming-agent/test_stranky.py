import json

from streamlit.testing.v1 import AppTest

from stranky import PILOT_DIR, PILOT_NOTES, load_pilots, summarize_pilot


def test_every_recorded_pilot_is_summarized_with_its_context():
    pilots = {pilot["Záznam"]: pilot for pilot in load_pilots()}
    assert set(pilots) == {path.name for path in PILOT_DIR.glob("*.json")}
    assert set(PILOT_NOTES) <= set(pilots)  # poznámky nemíří na neexistující záznamy
    criterion = pilots["2026-11-30-pilot-kriterium.json"]
    assert (criterion["Režim"], criterion["Scénáře prošly"], criterion["Kontroly prošly"]) == ("C", "2/2", "21/21")
    assert criterion["Volání"] == 3 and criterion["Neúspěšná volání"] == 0 and criterion["Vstupní tokeny"] > 0
    first = pilots["2026-11-17-prvni-beh.json"]  # selhaný běh zůstává vidět, režim C doplněný
    assert first["Režim"] == "C" and first["Scénáře prošly"] == "0/1" and "konfigurace" in first["Poznámka"]
    assert pilots["2026-11-28-rezim-b-pilot-2.json"]["Režim"] == "B"


def test_summary_tolerates_missing_fields_and_sanitizes_label_values(tmp_path):
    path = tmp_path / "divny.json"
    path.write_text(json.dumps({"mode": "**X**", "started_at_utc": "[odkaz](http://x)",
                                "scenarios": [{"turns": [{"calls": [{"status": "timeout"}]}]}]}), encoding="utf-8")
    pilot = summarize_pilot(path)
    assert (pilot["Režim"], pilot["Datum"]) == ("?", "?")
    assert pilot["Volání"] == 1 and pilot["Neúspěšná volání"] == 1 and pilot["Medián latence (s)"] is None
    assert summarize_pilot(_empty(tmp_path))["Scénáře prošly"] == "0/0"


def _empty(tmp_path):
    path = tmp_path / "prazdny.json"
    path.write_text("{}", encoding="utf-8")
    return path


def test_about_and_results_pages_render_without_calling_a_model():
    for page in ("about_page", "results_page"):
        app = AppTest.from_string(f"import stranky\nstranky.{page}()").run()
        assert not app.exception
    results = AppTest.from_string("import stranky\nstranky.results_page()").run()
    assert [metric.label for metric in results.metric] == [
        "Záznamy pilotů", "Scénáře prošly", "Volání modelu", "Neúspěšná volání", "Medián latence"]
    assert results.metric[0].value == str(len(list(PILOT_DIR.glob("*.json"))))
