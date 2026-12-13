"""Opakovatelné experimenty. Síťovou část adaptéru nahrazují doložené nebo připravené vstupy."""
import json

import porovnani_rezimu as pilots
from codex_adapter import CodexModel
from guards import ActionKind, Verdict
from loop import ModelTurn, run_turn
from state import IntentState, Status


CASES = {
    "zmena_nazoru": ("Změna názoru", "Nahradí TypeScript dříve potvrzený Python?"),
    "nevim": ("Odpověď „nevím“", "Nabídne agent možnosti a zapíše uživatelovu volbu?"),
    "staci": ("Ukončení", "Odliší agent větu „Ještě nestačí“ od příkazu /staci?"),
    "citace": ("Chybějící citace", "Co se stane s vymyšleným rozpočtem a dvojitou otázkou?"),
    "vyhrada": ("Souhlas s výhradou", "Stačí k potvrzení návrhu slova „Ano, souhlasím“, když za nimi následuje „ale“?"),
    "vypadek": ("Výpadek modelu", "Zachová se po vypršení času záměr a půjde pokračovat?"),
}


class OfflineModel(CodexModel):
    """I při timeoutu běží stejná náhradní odpověď jako v chatu. CLI se nespouští."""

    def _call(self, prompt, schema, parse, repair=False):
        if not self.responses:
            raise ValueError("Chybí další uložený návrh pro tento tah.")
        response = self.responses.pop(0)
        self.calls.append({"status": "timeout" if response is None else "ok",
                           "response": response, "repair": repair})
        return None if response is None else parse(json.dumps(response))[0]


def control_inputs():
    question = {"kind": "otazka", "target": "prostor", "text": "Kde se bude koncert konat?",
                "what_changes": "Podle místa vybereme ozvučení a kapacitu."}
    proposals = [
        ModelTurn.model_validate({
            "delta": {"facts": [
                {"text": "Komorní koncert", "kind": "zamer", "quote": "komorní koncert"},
                {"text": "Rozpočet 10 000 Kč", "kind": "omezeni", "quote": "10 000 Kč"}],
                "open_points": [{"text": "Místo konání", "kind": "smer", "ref": "prostor"}]},
            "action": {**question, "text": "Kde bude koncert? Kolik přijde lidí?"}}),
        ModelTurn.model_validate({"action": question}),
    ]
    return [("Chci uspořádat komorní koncert pro náš spolek.", [p.model_dump(mode="json") for p in proposals])]


def inputs(case):
    if case in pilots.SCENARIOS.values():
        record = pilots.pilot("C", case)
        messages = [m.content for m in record["state"].messages if m.role == "user"]
        return [(m, [c["response"] for c in t["calls"]])
                for m, t in zip(messages, record["turns"], strict=True)]
    summary = {"kind": "shrnuti"}
    if case == "citace":
        return control_inputs()
    if case == "vyhrada":
        return [
            ("Navrhni místo konání.", [{"delta": {"proposals": [{"kind": "smer", "text": "Koncert venku"}]},
                                         "action": summary}]),
            ("Ano, souhlasím, ale venku to nepůjde.", [
                {"delta": {"confirmations": [{"item_id": "b1", "quote": "Ano, souhlasím"}]}, "action": summary}]),
        ]
    if case == "vypadek":
        return [
            ("Chci uspořádat koncert.", [{"delta": {"facts": [
                {"kind": "zamer", "text": "Koncert", "quote": "uspořádat koncert"}]}, "action": summary}]),
            ("Co dál?", [None]),
            ("První krok bude rezervace sálu.", [{"delta": {"facts": [
                {"kind": "krok", "text": "Rezervace sálu", "quote": "rezervace sálu"}]}, "action": summary}]),
        ]
    raise ValueError("Neznámý experiment.")


def checks(case, state, turns):
    results = [t["result"] for t in turns]
    if case == "zmena_nazoru":
        old, new = state.find("b2"), state.find("b4")
        return [("Python byl nahrazen a odkazuje na nový bod", old and old.status == Status.REPLACED
                 and "Python" in old.text and old.replaced_by == "b4"),
                ("TypeScript má vlastní potvrzení", new and new.status == Status.CONFIRMED and "TypeScript" in new.text)]
    if case == "nevim":
        options = results[1].action.options
        return [("Po nejistotě přišla nabídka možností", results[1].action.kind == ActionKind.OFFER and len(options) >= 2),
                ("První volba se promítla do potvrzených bodů", options and
                 any(i.text == options[0] and i.answers == results[1].action.target
                     for i in state.with_status(Status.CONFIRMED)))]
    if case == "staci":
        return [("Věta s negací rozhovor neukončila", results[1].action.kind != ActionKind.FINISH),
                ("Příkaz ukončil rozhovor bez dalšího volání", state.finished and not turns[-1]["calls"]
                 and results[-1].action.kind == ActionKind.FINISH)]
    if case == "citace":
        item = state.find("b2")
        return [("Rozpočet bez citace zůstal návrhem", item and item.status == Status.PROPOSED
                 and "10 000" in item.text and bool(results[0].violations)),
                ("Po jedné opravě zůstala jediná otázka", [a.verdict for a in results[0].attempts]
                 == [Verdict.RETRY, Verdict.OK] and results[0].message.count("?") == 1)]
    if case == "vyhrada":
        item = state.find("b1")
        return [("Kontrola zachytila výhradu za citací", any("výhradu" in v for v in results[1].violations)),
                ("Návrh zůstal nepotvrzený", item and item.status == Status.PROPOSED)]
    return [("Při výpadku přišlo náhradní shrnutí s původním záměrem", turns[1]["calls"][0]["status"] == "timeout"
             and results[1].action.kind == ActionKind.SUMMARIZE and "Koncert" in results[1].message),
            ("Následující tah zachoval záměr a přidal první krok",
             {i.text for i in state.with_status(Status.CONFIRMED)} == {"Koncert", "Rezervace sálu"})]


def run(case):
    state, model, turns = IntentState(), OfflineModel(model="offline"), []
    for message, responses in inputs(case):
        first = len(model.calls)
        model.responses = list(responses)
        result = run_turn(state, message, model)
        if model.responses:
            raise ValueError("Návrhy v uloženém scénáři neodpovídají průběhu.")
        turns.append({"result": result, "calls": model.calls[first:],
                      "items_after": state.model_dump(mode="json")["items"]})
    tests = [(label, bool(ok)) for label, ok in checks(case, state, turns)]
    return {"state": state, "turns": turns, "checks": tests, "passed": all(ok for _, ok in tests)}
