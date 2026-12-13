"""Místní Streamlit UI; model se volá jen po odeslání zprávy (v režimu B i po Stačí)."""
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import streamlit as st
from pydantic import ValidationError

import experimenty
import kniha
import mapa
import porovnani_rezimu as porovnani
import prezentace
import pribeh
import stranky
import studio
import strom
import ui_theme
import varianty
from codex_adapter import (
    BASELINE_INSTRUCTIONS, BASELINE_STOP, CONFIG, INSTRUCTIONS, BaselineModel, CodexModel, output_schema,
)
from guards import ActionKind
from loop import TurnResult, run_turn
from render import coverage, missing_categories, render_evidence, render_overview
from vizualizace import diff_states, history, intent_map_dot, provenance, strategy_label, timeline_points, turn_checks
from state import STOP_COMMAND, Depth, IntentState, InvalidTransition, Kind, Message, Status, normalize


MODEL_NAME, TIMEOUT = "gpt-6-astra", 120
APP_DIR = Path(__file__).resolve().parent
PLAYER_FILES = ("prezentace.html", "prezentace.css", "prezentace.js")
MAP_FILES = ("mapa.html", "mapa.css", "mapa.js")
STUDIO_FILES = ("laborator.html", "laborator.css", "laborator.js")
STORY_FILES = ("pribeh.html", "pribeh.css", "pribeh.js")
STORY_PAGE = None
TREE_FILES = ("strom.css", "strom.js")
CONTROL_DEMO = "Simulace · Zásah pravidel"
MAP_PAGE = None
MODES = {"C": "C – stavový agent", "B": "B – srovnávací chat bez panelu"}
MODELS = {"C": CodexModel, "B": BaselineModel}
DEPTHS = {Depth.BRIEF: "stručně", Depth.NORMAL: "normálně", Depth.DETAILED: "podrobně"}
KINDS = {Kind.INTENT: "Záměr", Kind.DIRECTION: "Směr", Kind.CONSTRAINT: "Omezení",
         Kind.SUCCESS: "Kritérium úspěchu", Kind.STEP: "Další krok", Kind.OTHER: "Jiné"}
AVATARS = {"user": ":material/person:", "assistant": ":material/lightbulb:"}
STARTER_ICONS = (":material/school:", ":material/celebration:", ":material/psychology:")
ABOUT_PAGE = None  # stránka „Jak to funguje“; nastaví ji run(), aby na ni šlo odkázat z chatu
# Náměty pro prázdný chat; stejné v obou režimech, aby nezvýhodňovaly jednu podmínku.
STARTERS = (
    "Chci malou aplikaci, která studentům pohlídá termíny zkoušek.",
    "Chci pro náš spolek uspořádat víkendovou akci, ale nevím jakou.",
    "Mám zatím mlhavý nápad na semestrální projekt z AI.",
)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def export_record(mode, model, state, turns, participant="", card="", restored_from=None, branch=None):
    """Úplný záznam relace pro vyhodnocení: stav, tahy, všechna volání včetně neúspěšných a verze."""
    record = {
        "exported_at_utc": now(),
        "mode": mode,
        "participant": participant,
        "card": card,
        "model_requested": model.model,
        "timeout_seconds": model.timeout,
        "config": list(CONFIG),
        "prompt_sha256": sha256(INSTRUCTIONS if mode == "C" else BASELINE_INSTRUCTIONS),
        "schema_sha256": sha256(json.dumps(output_schema(), sort_keys=True)) if mode == "C" else None,
        "source_sha256": {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                          for path in sorted(APP_DIR.iterdir())
                          if (path.suffix == ".py" and not path.name.startswith("test_"))
                          or path.name in PLAYER_FILES + MAP_FILES + STUDIO_FILES + TREE_FILES + STORY_FILES
                          + ("studio.css", "uvod.svg")},
        "state": state.model_dump(mode="json"),
        "turns": [{**{key: value for key, value in turn.items() if key != "result"},
                   "result": turn["result"].model_dump(mode="json") if turn["result"] is not None else None}
                  for turn in turns],
        "all_calls": model.calls,
    }
    if restored_from is not None:
        # Navázaná relace: část tahů vznikla dřív a možná se starší verzí zdrojů.
        record["restored_from"] = restored_from
    if branch is not None:
        record["branch"] = branch
    return json.dumps(record, ensure_ascii=False, indent=2)


def load_record(raw: bytes) -> dict:
    """Ověří exportovaný záznam a vrátí části relace. Neúplný záznam odmítne, nic nedomýšlí."""
    try:
        record = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError) as error:
        raise ValueError("Soubor není záznam relace ve formátu JSON.") from error
    if not isinstance(record, dict) or record.get("mode") not in tuple(MODES):
        raise ValueError("Soubor není záznam relace z této aplikace.")
    try:
        state = IntentState.model_validate(record["state"])
        turns = [{**turn, "result": None if turn["result"] is None else TurnResult.model_validate(turn["result"])}
                 for turn in record["turns"]]
        for call in (call for turn in turns for call in turn["calls"]):
            if not isinstance(call["status"], str):  # chat čte status a čas každého volání
                raise TypeError("status")
            float(call["elapsed_seconds"])
        calls = list(record["all_calls"])
        model, timeout = str(record["model_requested"]), float(record["timeout_seconds"])
    except (KeyError, TypeError, ValueError, ValidationError, OverflowError) as error:
        raise ValueError("Záznam je poškozený nebo z nekompatibilní verze aplikace.") from error
    if sum(message.role == "assistant" for message in state.messages) != len(turns):
        raise ValueError("Záznam je neúplný: počet odpovědí agenta neodpovídá počtu tahů.")
    if record["mode"] == "C" and any(turn["result"] is None for turn in turns):
        raise ValueError("Záznam režimu C nemá výsledky všech tahů.")
    return {"mode": record["mode"], "state": state, "turns": turns, "calls": calls, "model": model,
            "timeout": timeout, "participant": str(record.get("participant", "")),
            "card": str(record.get("card", ""))}


def export_file_name(mode, participant, prefix="brainstorming", extension="json"):
    code = re.sub(r"[^A-Za-z0-9_-]", "", participant) or "relace"
    return f"{prefix}-{mode}-{code}-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.{extension}"


def plural(count, one, few, many):
    """České tvary podle počtu: 1 návrh, 2–4 návrhy, 5 a víc (i 0) návrhů."""
    return one if count == 1 else few if 2 <= count <= 4 else many


def busy():
    return st.session_state.pending is not None or getattr(st.session_state, "pending_stop", False)


def can_change():
    return not busy() and not st.session_state.intent.finished


def mode_locked():
    # Režim platí od prvního volání modelu, ne až od první uložené zprávy: i neúspěšné
    # volání patří do záznamu podmínky, ve které vzniklo (export C nesmí nést selhání B).
    return bool(st.session_state.intent.messages or st.session_state.model.calls)


def finish_turn(working, result, calls, started):
    st.session_state.intent = working
    st.session_state.turns.append({"result": result, "calls": calls, "mode": st.session_state.mode,
                                   "started_at_utc": started, "finished_at_utc": now(),
                                   # Snímek bodů po tahu pro přehrávač vývoje; jako JSON, ať přežije hot reload.
                                   "items_after": [item.model_dump(mode="json") for item in working.items]})
    if st.session_state.mode == "C" and not working.finished:
        st.session_state.turns[-1]["checkpoint"] = varianty.checkpoint(working, len(st.session_state.model.calls))
    st.session_state.action_error = None
    st.session_state.failed_message = None
    st.session_state.last_action = None  # model už viděl nový stav; vrácení by rozpojilo stav a rozhovor


def complete_turn(message, *, stop=False):
    if st.session_state.mode == "B":
        complete_baseline_turn(message, stop=stop)
        return
    model = st.session_state.model
    first_call, started = len(model.calls), now()
    # Neočekávaná chyba nesmí nechat půlku delty ve viditelném stavu.
    working = st.session_state.intent.model_copy(deep=True)
    if stop:
        working.request_stop()
    try:
        result = run_turn(working, message, model)
    except Exception as error:
        st.session_state.action_error = (
            f"Tah se neuložil ({type(error).__name__}). Původní body zůstaly beze změny."
        )
        st.session_state.failed_message = message
        return
    finish_turn(working, result, model.calls[first_call:], started)


def complete_baseline_turn(message, *, stop=False):
    """Režim B: model vidí jen historii zpráv; přehled po Stačí píše on, ne kód."""
    model = st.session_state.model
    first_call, started = len(model.calls), now()
    working = st.session_state.intent.model_copy(deep=True)
    stop = stop or normalize(message) == STOP_COMMAND
    if stop and not working.messages and not message:
        reply = render_overview(working)  # není co shrnout; bez modelu
    else:
        try:
            reply = model(working.messages, BASELINE_STOP if stop else message)
        except Exception as error:
            # Jako v C: chyba se ohlásí jednou a zpráva se při dalším překreslení znovu neposílá.
            st.session_state.action_error = (f"Tah se neuložil ({type(error).__name__}). "
                                             "Zpráva se neuložila, pošli ji prosím znovu.")
            st.session_state.failed_message = message or None
            return
    if reply is None:
        st.session_state.action_error = (f"Volání Codexu selhalo ({model.calls[-1]['status']}). "
                                         "Zpráva se neuložila, pošli ji prosím znovu.")
        st.session_state.failed_message = message or None
        return
    if message:
        working.messages.append(Message(role="user", content=message))
    working.messages.append(Message(role="assistant", content=reply))
    working.turn += 1
    if stop:
        working.request_stop()
        working.finished = True
    finish_turn(working, None, model.calls[first_call:], started)


def submit_message():
    message = st.session_state.chat_prompt
    if can_change() and message and message.strip():
        st.session_state.pending = message
        st.session_state.action_error = None


QUICK_REPLIES = ("Nevím.", "Shrň, co zatím máme.")


def send_quick(text):
    # Rychlá odpověď je obyčejná zpráva uživatele; jde stejnou cestou jako text z chatu.
    if can_change() and st.session_state.intent.messages:
        st.session_state.pending = text
        st.session_state.action_error = None


def pick_option(item_id):
    """Výběr možnosti přímo v chatu = potvrzení návrhu v panelu (bez modelu, s vrácením)."""
    change_item("confirm", item_id)


def send_starter(text):
    # Námět je jen předvyplněná první zpráva; odejde stejnou cestou jako text z chatu.
    if can_change() and not st.session_state.intent.messages:
        st.session_state.pending = text
        st.session_state.action_error = None


def fresh_session():
    """Relace bez zprávy a bez volání modelu; jen do ní lze načíst záznam, aby se nic nemíchalo."""
    return can_change() and not st.session_state.intent.messages and not st.session_state.model.calls


def import_record(upload):
    if upload is None or not fresh_session():
        return
    raw = upload.getvalue()
    try:
        if upload.name.lower().endswith(".zip"):
            restore_tree(raw, upload.name)
            return
        parts = load_record(raw)
    except ValueError as error:
        st.session_state.action_error = str(error)
        return
    model = MODELS[parts["mode"]](model=parts["model"], timeout=parts["timeout"])
    model.calls = parts["calls"]
    parts["state"]._event("obnoveno_ze_zaznamu", detail=upload.name)
    restored = {
        "mode": parts["mode"], "model": model, "intent": parts["state"], "turns": parts["turns"],
        "participant": parts["participant"], "card": parts["card"], "action_error": None, "failed_message": None,
        "restored_from": {"file": upload.name, "sha256": hashlib.sha256(raw).hexdigest()},
    }
    for key, value in restored.items():
        st.session_state[key] = value
    # Volby režimu a hloubky ukazují obnovený stav, ne starou hodnotu widgetu (jako v change_mode).
    st.session_state.mode_choice = MODES[parts["mode"]]
    st.session_state.depth_choice = DEPTHS[parts["state"].depth]


def stop_conversation():
    if not can_change():
        return
    if st.session_state.mode == "B":
        st.session_state.pending_stop = True  # přehled píše model; volání proběhne se spinnerem
    else:
        complete_turn("", stop=True)


ACTION_NAMES = {"confirm": "potvrzení", "edit": "úpravu", "reject": "odmítnutí", "skip": "přeskočení"}


def path_key(key):
    """Rozliší widgety různých cest i v prohlížeči, kde může zůstat rozepsaná úprava."""
    number = getattr(st.session_state, "path_id", 0)
    return f"{key}_path_{number}" if number else key


def change_item(action, item_id):
    if not can_change():
        return
    before = st.session_state.intent.model_copy(deep=True)
    try:
        if action == "edit":
            st.session_state.intent.edit(item_id, st.session_state[path_key(f"edit_{item_id}")])
        else:
            getattr(st.session_state.intent, action)(item_id)
    except InvalidTransition as error:
        st.session_state.action_error = str(error)
    else:
        st.session_state.action_error = None
        st.session_state.last_action = {"state": before, "label": f"{ACTION_NAMES[action]} {item_id}"}


def undo_last():
    """Vrátí poslední akci v panelu. Log si ji ponechá a doplní vrácení, aby export nic nezamlčel."""
    undo = st.session_state.last_action
    if undo is None or not can_change():
        return
    current, restored = st.session_state.intent, undo["state"]
    restored.log = current.log
    restored._event("vraceno", detail=f"vráceno: {undo['label']}")
    st.session_state.intent = restored
    st.session_state.last_action = None
    st.session_state.action_error = None


def change_depth():
    if not can_change():
        return
    depth = next(depth for depth, label in DEPTHS.items() if label == st.session_state[path_key("depth_choice")])
    if depth != st.session_state.intent.depth:
        st.session_state.intent.set_depth(depth)


def change_mode():
    # Režim se volí jen před prvním voláním modelu, aby jedna relace nemíchala dvě podmínky.
    if not can_change() or mode_locked():
        st.session_state.mode_choice = MODES[st.session_state.mode]  # volba v UI ukazuje platný režim
        return
    mode = next(key for key, label in MODES.items() if label == st.session_state.mode_choice)
    if mode != st.session_state.mode:
        previous = st.session_state.model
        st.session_state.mode = mode
        # Zámek výše zaručuje, že předchozí model ještě nic nevolal; záznam začíná prázdný.
        st.session_state.model = MODELS[mode](model=previous.model, timeout=previous.timeout)


def new_conversation(confirmed=False):
    # Při více cestách si vyžádáme potvrzení i po ukončení aktuálního rozhovoru.
    if busy() or not (st.session_state.intent.finished or st.session_state.other_paths):
        return
    if st.session_state.other_paths and not confirmed:
        st.session_state.confirm_reset = True
        return
    for key in list(st.session_state):
        del st.session_state[key]


def current_path():
    return {key: st.session_state[key] for key in
            ("intent", "turns", "model", "last_action", "action_error", "failed_message")}


def path_title(number):
    name = st.session_state.path_names.get(number)
    return f"{number} · {name}" if name else varianty.label(number)


def activate_path(number, path):
    s = st.session_state
    s.other_paths[s.path_id] = current_path()
    s.other_paths.pop(number, None)
    s.path_id = number
    s.update(path)
    s.confirm_reset = False
    s.path_choice = path_title(number)


def switch_path():
    s = st.session_state
    if not busy():
        target = next((i for i in s.other_paths if path_title(i) == s.path_choice), None)
        if target is not None:
            activate_path(target, s.other_paths[target])
            return
    s.path_choice = path_title(s.path_id)


def branch_after(number):
    s = st.session_state
    if s.mode != "C" or busy():
        return
    try:
        state, turns, calls = varianty.fork(s.intent, s.turns, s.model.calls, number)
    except ValueError as error:
        s.action_error = str(error)
        return
    child = len(s.routes)
    model = CodexModel(model=s.model.model, timeout=s.model.timeout)
    model.calls = calls
    state._event("odbocka", detail=f"{varianty.label(s.path_id)} → {varianty.label(child)}, po tahu {number}")
    s.routes[child] = {"parent": s.path_id, "after_turn": number}
    activate_path(child, {"intent": state, "turns": turns, "model": model, "last_action": None,
                          "action_error": None, "failed_message": None})


def demo_branch():
    """Celý pilot držíme jako originál, pokračovat se bude v nové cestě po prvním tahu."""
    s = st.session_state
    if s.mode != "C" or not fresh_session():
        return
    try:
        path = porovnani.PILOTS / porovnani.FILES["C"]
        raw = path.read_bytes()
        record = porovnani.pilot("C", "zmena_nazoru")
        # Pilot ukládá celé stavy po tazích, pro přehrávač B/C stačí pouze body.
        case = next(c for c in json.loads(raw)["scenarios"] if c["name"] == "zmena_nazoru")
        model = CodexModel(model=record["model"], timeout=TIMEOUT)
        for turn, saved in zip(record["turns"], case["turns"], strict=True):
            model.calls.extend(turn["calls"])
            snapshot = IntentState.model_validate(saved["state_after"])
            if not snapshot.finished:
                turn["checkpoint"] = varianty.checkpoint(snapshot, len(model.calls))
        varianty.fork(record["state"], record["turns"], model.calls, 1)
        digest = hashlib.sha256(raw).hexdigest()
    except (OSError, ValueError, TypeError, KeyError, StopIteration):
        s.action_error = "Ukázku se nepodařilo načíst. Původní relace zůstala beze změny."
        return
    s.model, s.turns, s.intent = model, record["turns"], record["state"]
    s.restored_from = {"file": path.name, "sha256": digest, "scenario": "zmena_nazoru", "synthetic": True}
    branch_after(1)


def branch_button(turn, number, prefix):
    if turn["result"].action.kind == ActionKind.FINISH:
        return
    if "checkpoint" not in turn:
        if prefix == "evo":
            st.caption("Starší záznam neobsahuje úplný stav. Odbočit půjde od nového tahu.")
        return
    st.button("Odbočit odtud", key=f"{prefix}_fork_{number}", icon=":material/alt_route:",
              on_click=branch_after, args=(number,), disabled=busy(),
              help=f"Nová varianta začne po tahu {number}. Pozdější zprávy a úpravy zůstanou v původní cestě.")


def path_export(number, path):
    s = st.session_state
    branch = {"id": number, **s.routes[number]} if number else None
    return export_record(s.mode, path["model"], path["intent"], path["turns"],
                         s.participant, s.card, s.restored_from, branch)


def tree_meta():
    s = st.session_state
    return strom.Metadata(active=s.path_id, winner=s.winner, names=[s.path_names.get(i, "") for i in s.routes],
                          synthetic=bool(s.restored_from and s.restored_from.get("synthetic")))


def paths_archive():
    s = st.session_state
    return strom.pack({**s.other_paths, s.path_id: current_path()}, tree_meta(), path_export)


def restore_tree(raw, filename):
    records, routes, meta = strom.unpack(raw, load_record)
    paths = {}
    for i, record in records.items():
        model = CodexModel(model=record["model"], timeout=record["timeout"])
        model.calls = record["calls"]
        extra = record["resume"]
        undo = {"state": extra.undo, "label": extra.label} if extra.undo else None
        paths[i] = dict(intent=record["state"], turns=record["turns"], model=model, last_action=undo,
                        action_error=extra.action_error, failed_message=extra.failed_message)
    active = paths.pop(meta.active)
    s = st.session_state
    s.update(active)
    s.update(mode="C", routes=routes, path_id=meta.active, other_paths=paths, winner=meta.winner,
             path_names=dict(enumerate(meta.names)), participant=records[0]["participant"], card=records[0]["card"],
             restored_from={"file": filename, "sha256": hashlib.sha256(raw).hexdigest(), "synthetic": meta.synthetic},
             show_tree=True, mode_choice=MODES["C"])
    s.path_choice = path_title(meta.active)
    if "depth_choice" in s:
        del s.depth_choice


def select_node():
    s = st.session_state
    target = s.tree_graph.pick
    if not busy() and type(target) is int and target in s.other_paths:
        activate_path(target, s.other_paths[target])


def rename_path():
    s = st.session_state
    if not busy():
        s.path_names[s.path_id] = " ".join(s[path_key("tree_name")].split())[:32]
        s.path_choice = path_title(s.path_id)


def mark_winner():
    s = st.session_state
    if not busy():
        s.winner = None if s.winner == s.path_id else s.path_id


def show_tree():
    s = st.session_state
    meta = tree_meta()
    svg = strom.diagram(s.routes, {**s.other_paths, s.path_id: current_path()}, meta)
    view = visual_component("strom", '<div class="tree" aria-label="Strom alternativních cest"></div>',
                            *((APP_DIR / name).read_text(encoding="utf-8") for name in TREE_FILES))
    view(data={"svg": svg, "active": s.path_id, "disabled": busy()}, key="tree_graph", on_pick_change=select_node)
    edit, winner, save = st.columns([3, 2, 2], vertical_alignment="bottom")
    edit.text_input("Název aktivní cesty", value=meta.names[s.path_id], placeholder=varianty.label(s.path_id),
                    key=path_key("tree_name"), on_change=rename_path, max_chars=32, disabled=busy())
    winner.button("Zrušit vítěze" if s.winner == s.path_id else "Vybrat vítěze", key="tree_win",
                  icon=":material/trophy:", on_click=mark_winner, disabled=busy())
    save.download_button("Obrázek SVG", data=svg, mime="image/svg+xml", file_name="strom.svg",
                         icon=":material/download:", key="tree_svg")
    st.caption("Kliknutím na uzel přepneš rozhovor. Celý strom včetně zpráv uložíš v bočním panelu jako ZIP.")


@st.dialog("Porovnání variant", width="large")
def compare_paths():
    s = st.session_state
    paths = {**s.other_paths, s.path_id: current_path()}
    ids = list(s.routes)
    right = s.path_id or ids[-1]
    left = s.routes[right]["parent"]
    if len(ids) > 2:
        a, b = st.columns(2)
        titles = {i: path_title(i) for i in ids}
        left = a.selectbox("Levá cesta", ids, index=left, format_func=titles.get)
        others = [i for i in ids if i != left]
        right = b.selectbox("Pravá cesta", others, index=others.index(right) if right in others else 0,
                            format_func=titles.get)
    parent, child = left, right
    after = strom.common_turn(s.routes, parent, child)
    st.image(varianty.diagram(parent, child, after, len(paths[parent]["turns"]),
                              len(paths[child]["turns"])), width="stretch")
    # Obě varianty porovnáme s posledním společným stavem. Nová ID mohou označovat odlišné body.
    shared = IntentState.model_validate({"items": paths[child]["turns"][after - 1]["items_after"]})
    for column, number in zip(st.columns(2), (parent, child)):
        path = paths[number]
        state = path["intent"]
        with column, st.container(key=f"route-side-{number == child}"):
            st.subheader(varianty.label(number))
            if s.path_names.get(number):
                st.text(s.path_names[number])
            st.caption("První odpověď po rozdělení")
            answer = user_message_of(state, after)
            st.text(answer or "Bez další zprávy uživatele.")
            st.markdown("#### Změny od rozdělení")
            changes = diff_states(shared, state)
            if not changes:
                st.caption("Žádná změna v bodech.")
            for icon, label, text in changes:
                st.caption(f"{icon} {label}")
                st.text(text)
            if len(path["turns"]) > after:
                st.markdown("#### Poslední odpověď agenta")
                st.text(state.messages[-1].content)
                for i, option in enumerate(state.messages[-1].options, 1):
                    st.text(f"{i}. {option}")


def show_paths():
    s = st.session_state
    if not s.other_paths:
        return
    with st.container(key="route-switch"):
        select, tree, compare = st.columns([4, 1, 1.4], vertical_alignment="center")
        if "path_choice" not in s:
            s.path_choice = path_title(s.path_id)
        select.segmented_control("Cesta rozhovoru", [path_title(i) for i in s.routes], required=True,
                                 key="path_choice", disabled=busy(),
                                 on_change=switch_path, label_visibility="collapsed")
        tree.toggle("Strom", key="show_tree", disabled=busy())
        if compare.button("Porovnat", icon=":material/compare_arrows:", key="compare_paths", disabled=busy()):
            compare_paths()
        if s.restored_from and s.restored_from.get("synthetic"):
            st.caption("Ukázka z pilotu „Změna názoru“. Nové zprávy už odešleš skutečnému modelu.")
        if s.path_id:
            route = s.routes[s.path_id]
            st.caption(f"{varianty.label(route['parent'])}  →  odbočení po tahu {route['after_turn']}. "
                       "Ostatní cesty zůstanou uložené v této relaci.")
        else:
            st.caption("Jsi v původním rozhovoru. Přepínání cest nevolá model.")
    if s.show_tree:
        show_tree()
    if s.get("confirm_reset"):
        st.warning("Nový rozhovor smaže všechny varianty v této relaci. Nejdřív si je můžeš stáhnout v ZIPu.")
        with st.container(horizontal=True):
            st.button("Smazat všechny cesty a začít znovu", on_click=new_conversation, args=(True,), key="reset_all")
            if st.button("Ponechat rozhovor", key="keep_paths"):
                s.confirm_reset = False
                st.rerun()


def show_item(item, disabled):
    # Klíč dává kontejneru CSS třídu st-key-card-<druh>-<stav>-<id>; podle ní ui_theme obarví kartu.
    with st.container(border=True, key=f"card-{item.kind.value}-{item.status.value}-{item.id}"):
        st.caption(f"{KINDS[item.kind]} · {item.id}")
        label, icon, color = provenance(item)
        st.badge(label, icon=icon, color=color)  # odkud bod pochází: citace, panel, nebo jen návrh agenta
        st.text(item.text)
        state = st.session_state.intent
        question = state.find(item.answers)
        if question is not None:
            st.text(f"Odpověď na: {question.text}")
        if item.depends_on:
            decisions = state.decisions()
            for key in item.depends_on:
                if key in decisions:
                    st.text(f"Navazuje na: {decisions[key].text}")
                elif parent := state.find(key):
                    st.text(f"Čeká na: {parent.text}")
        if item.status is Status.CONFIRMED and item.quote:
            st.caption("Opřeno o citaci uživatele:")
            st.text(f"„{item.quote}“")
        if item.replaces and item.status is Status.PROPOSED:
            st.caption("Potvrzením nebo uložením úpravy nahradíš tento bod:")
            st.text(st.session_state.intent.get(item.replaces).text)
        if item.status is Status.OPEN:
            st.button("Přeskočeno" if item.skipped else "Přeskočit", key=f"skip_{item.id}",
                      on_click=change_item, args=("skip", item.id), disabled=disabled or item.skipped)
            return
        accept, reject = st.columns(2)
        if item.status is Status.PROPOSED:
            accept.button("Potvrdit", key=f"confirm_{item.id}", type="primary",
                          on_click=change_item, args=("confirm", item.id), disabled=disabled)
        reject.button("Odmítnout", key=f"reject_{item.id}", on_click=change_item,
                      args=("reject", item.id), disabled=disabled)
        with st.expander("Upravit bod"):
            with st.form(path_key(f"form_{item.id}")):
                st.text_area(f"Text bodu {item.id}", value=item.text, key=path_key(f"edit_{item.id}"),
                             disabled=disabled)
                st.form_submit_button(
                    "Uložit a potvrdit" if item.status is Status.PROPOSED else "Uložit úpravu",
                    key=path_key(f"save_{item.id}"), on_click=change_item, args=("edit", item.id), disabled=disabled,
                )


def show_picks(state, index, options, target, disabled):
    """U poslední nabídky jde možnost zvolit rovnou v chatu. Popisky jsou čísla, ne text modelu."""
    choices = {normalize(p.text): p for p in state.with_status(Status.PROPOSED) if p.answers == target}
    proposals = [(number, choices[normalize(option)]) for number, option in enumerate(options, 1)
                 if normalize(option) in choices]
    if not proposals:
        return
    with st.container(horizontal=True, key=f"picks-{index}", vertical_alignment="center"):
        st.caption("Vyber rovnou:")
        for number, item in proposals:
            st.button(f"Zvolit {number}", key=f"pick_{index}_{number}", icon=":material/check:",
                      on_click=pick_option, args=(item.id,), disabled=disabled, width="content")


def show_coverage(state):
    levels = coverage(state)
    done = sum(level == "potvrzeno" for _, _, level in levels)
    st.markdown("#### Pokrytí záměru")
    st.html(ui_theme.coverage_html(levels))
    st.progress(done / len(levels), text=f"Potvrzeno {done} z {len(levels)} oblastí")


def show_panel(state, disabled):
    show_coverage(state)
    undo = st.session_state.last_action
    if undo is not None and not state.finished:
        st.button(f"Vrátit {undo['label']}", key="undo", icon=":material/undo:", on_click=undo_last,
                  disabled=disabled, help="Vrátí poslední akci v panelu. V historii zůstane akce i její vrácení.")
    points, mind_map, evolution, timeline = st.tabs([
        ":material/checklist: Body", ":material/account_tree: Mapa", ":material/slow_motion_video: Vývoj",
        ":material/history: Historie"], key="panel_tabs", on_change="rerun")
    with points:
        show_points(state, disabled)
    with mind_map:
        if mind_map.open and st.session_state.turns:
            live_studio("inline")
        if MAP_PAGE is not None:
            st.page_link(MAP_PAGE, label="Otevřít interaktivní mapu", icon=":material/hub:", disabled=busy())
        with st.expander("Statická mapa", expanded=not st.session_state.turns):
            st.caption("Plně potvrzené · čárkovaně návrhy · tečkovaně otázky · vybledle chybějící oblasti")
            if any(item.depends_on for item in state.items):
                st.caption("Fialová šipka vede od předpokladu k rozhodnutí, které na něm závisí.")
            st.graphviz_chart(intent_map_dot(state), width="stretch")
    with evolution:
        if st.button("Prezentační režim", key="present_evolution", icon=":material/slideshow:", disabled=busy()):
            show_presentation()
        show_evolution(state)
    with timeline:
        show_history(state)


@st.cache_resource
def visual_component(name, html, css, js):
    # Streamlit drží registr komponent i po změně zdrojů. Nová verze dostane vlastní jméno.
    version = sha256(html + css + js)[:12]
    return st.components.v2.component(f"{name}_{version}", html=html, css=css, js=js)


def show_player(frames, mode, source):
    player = visual_component("prezentace", *((APP_DIR / name).read_text(encoding="utf-8") for name in PLAYER_FILES))
    player(data={"frames": frames, "mode": mode, "source": source}, key="presentation_player")


@st.dialog("Prezentační režim", width="large", on_dismiss="rerun")
def show_presentation():
    mode, state, turns = st.session_state.mode, st.session_state.intent, st.session_state.turns
    upload = st.file_uploader("Přehrát rozhovor z JSON", type="json", key="presentation_file",
                              max_upload_size=10, help="Jen pro čtení. Odebráním souboru se vrátíš k aktuální relaci.")
    if upload is not None:
        try:
            parts = load_record(upload.getvalue())
        except ValueError:
            st.error("Soubor nelze přehrát. Vyber úplný záznam JSON stažený z této aplikace.")
            return
        mode, state, turns = parts["mode"], parts["state"], parts["turns"]
    if not turns:
        st.info("Zatím není co přehrát. Nahraj uložený rozhovor nebo nejdřív napiš agentovi.")
        return
    show_player(prezentace.slides(mode, state, turns), mode,
                "Záznam JSON" if upload is not None else "Aktuální rozhovor")


def story_input(choice):
    s = st.session_state
    branches, active = [], None
    if choice == "Aktuální rozhovor":
        mode, state, turns = s.mode, s.intent, s.turns
        if s.other_paths:
            names = {i: path_title(i) for i in s.routes}
            paths = {i: p["intent"] for i, p in s.other_paths.items()}
            paths[s.path_id] = state
            active = names[s.path_id]
            if st.checkbox("Zahrnout i ostatní cesty", value=True, key="story_branches"):
                branches = pribeh.branch_summary(paths, s.routes, names, s.winner, s.path_id)
    elif choice == "Vlastní JSON nebo ZIP":
        file = st.file_uploader("Rozhovor nebo celý strom", type=["json", "zip"], key="story_upload",
                                max_upload_size=64)
        if file is None:
            return None
        if file.name.lower().endswith(".zip"):
            records, routes, meta = strom.unpack(file.getvalue(), load_record)
            names = {i: (f"{i} · {name}" if name else varianty.label(i)) for i, name in enumerate(meta.names)}
            selected = st.selectbox("Hlavní cesta", list(routes), index=meta.active, format_func=names.get)
            active = names[selected]
            record = records[selected]
            if st.checkbox("Zahrnout i ostatní cesty", value=True, key="story_zip_branches"):
                branches = pribeh.branch_summary({i: p["state"] for i,p in records.items()},
                                                 routes, names, meta.winner, selected)
        else:
            record = load_record(file.getvalue())
        mode, state, turns = record["mode"], record["state"], record["turns"]
    else:
        record = porovnani.pilot("C", porovnani.SCENARIOS[choice.removeprefix("Ukázka · ")])
        mode, state, turns = "C", record["state"], record["turns"]
    source = choice if choice.startswith("Ukázka") else f"Režim {mode} · " + (active or "Rozhovor")
    return pribeh.chapters(mode, state, turns, branches=branches, active=active), source


def story_page():
    heading, picker, save = st.columns([3, 2, 1.4], vertical_alignment="center")
    heading.title("Příběh nápadu")
    choices = (["Aktuální rozhovor"] if st.session_state.get("turns") else []) + [
        "Ukázka · " + name for name in porovnani.SCENARIOS] + ["Vlastní JSON nebo ZIP"]
    choice = picker.selectbox("Zdroj příběhu", choices, key="story_source", label_visibility="collapsed")
    try:
        source = story_input(choice)
        if not source:
            st.caption("Nahraj export z aplikace. Otevřený rozhovor zůstane beze změny.")
            return
        slides, pdf = kniha.publish(*source)
    except (ValueError, KeyError, TypeError, OSError) as error:
        st.error(str(error) if isinstance(error, ValueError) else "Příběh nelze sestavit. Ověř zdroj.")
        return
    save.download_button("Stáhnout PDF", data=pdf, file_name="pribeh-napadu.pdf", mime="application/pdf",
                         type="primary", key="story_pdf", on_click="ignore", icon=":material/download:")
    view = visual_component("pribeh", *((APP_DIR / name).read_text(encoding="utf-8") for name in STORY_FILES))
    view(data={"slides": slides}, key="story_player")
    st.caption("Snímky můžeš přepínat šipkami. Příběh vznikl z uložených dat bez volání modelu. "
               "Před sdílením PDF zkontroluj citace a názvy cest.")


def visual_source(studio_view=False):
    prefix = "studio" if studio_view else "map"
    title, source = st.columns([3, 2], vertical_alignment="center")
    title.title("Živé studio" if studio_view else "Mapa myšlenek")
    live = st.session_state.get("mode") == "C" and bool(st.session_state.get("turns"))
    options = (["Aktuální rozhovor"] if live else []) + [
        "Ukázka · " + label for label in porovnani.SCENARIOS
    ] + ([CONTROL_DEMO] if studio_view else []) + ["Vlastní JSON"]
    choice = source.selectbox("Zdroj studia" if studio_view else "Zdroj mapy", options,
                              label_visibility="collapsed", key=prefix + "_source")
    if choice == CONTROL_DEMO:
        return (*studio.control_demo(), choice)
    if choice == "Aktuální rozhovor":
        state, turns = st.session_state.intent, st.session_state.turns
    elif choice == "Vlastní JSON":
        file = st.file_uploader("Záznam režimu C", type="json", key=prefix + "_file", max_upload_size=10)
        if file is None:
            st.caption("Nahraj export z režimu C. Rozhovor zůstane beze změny.")
            return
        try:
            parts = load_record(file.getvalue())
        except ValueError:
            st.error("Soubor nelze otevřít. Vyber úplný záznam z této aplikace.")
            return
        if parts["mode"] != "C":
            st.error("Režim B neukládá jednotlivé body. Vyber záznam režimu C.")
            return
        state, turns = parts["state"], parts["turns"]
    else:
        try:
            scenario = porovnani.SCENARIOS[choice.removeprefix("Ukázka · ")]
            record = porovnani.pilot("C", scenario)
        except (OSError, KeyError, TypeError, ValueError):
            st.error("Ukázka není dostupná. Vyber jiný zdroj.")
            return
        state, turns = record["state"], record["turns"]
    return state, turns, choice


def show_studio(state, turns, source, key, start=None, offline=False):
    if not turns:
        st.info("Záznam zatím nemá žádnou odpověď.")
        return
    simulation = source == CONTROL_DEMO or offline
    try:
        frames = studio.frames(state, turns, KINDS, simulation)
    except (TypeError, ValueError, OverflowError):
        st.error("Studio nedokáže přečíst body nebo údaje o voláních v tomto záznamu.")
        return
    view = visual_component("studio", *((APP_DIR / name).read_text(encoding="utf-8") for name in STUDIO_FILES))
    view(data={"frames": frames, "source": source, "start": start,
               "view": "trace" if simulation or start is not None else "network"}, key=key)


def live_studio(key, start=None):
    s = st.session_state
    source = varianty.label(s.path_id) if s.other_paths else "Aktuální rozhovor"
    show_studio(s.intent, s.turns, source, path_key(key), start)


@st.dialog("Rentgen rozhodování", width="large")
def inspect_turn(number):
    live_studio(f"trace_{number}", number - 1)


def studio_page():
    record = visual_source(studio_view=True)
    if record:
        state, turns, source = record
        if source == "Aktuální rozhovor":
            live_studio("studio_page")
        else:
            show_studio(state, turns, source, "studio_page")


def run_experiments(case=None):
    s = st.session_state
    s.lab_case = case or s.get("lab_case", "citace")
    results = s.setdefault("lab_results", {})
    for code in ([case] if case else experimenty.CASES):
        try:
            results[code] = experimenty.run(code)
        except (ValueError, KeyError, TypeError, OSError, IndexError, RuntimeError) as error:
            results[code] = {"passed": False, "error": type(error).__name__, "checks": []}


def lab_page():
    s = st.session_state
    results = s.get("lab_results", {})
    selected = s.get("lab_case")
    title, actions = st.columns([3, 1], vertical_alignment="center")
    title.title("Experimentální laboratoř")
    actions.button("Spustit všech 6", type="primary", key="lab_all", icon=":material/play_arrow:",
                   on_click=run_experiments, width="stretch")
    st.caption("Vyber scénář. Agent znovu zpracuje uložené návrhy nebo připravenou chybu. "
               "Pravidla běží lokálně, bez připojení k modelu a bez změn v chatu.")
    passed = sum(r["passed"] for r in results.values())
    with st.container(key="lab-console"):
        st.markdown(f"**Úspěšné scénáře  {passed} / {len(experimenty.CASES)}**"
                    f"　·　Neúspěšné {len(results) - passed}　·　Zbývá {len(experimenty.CASES) - len(results)}")
        for offset in (0, 3):
            for col, code in zip(st.columns(3), list(experimenty.CASES)[offset:offset+3]):
                label, question = experimenty.CASES[code]
                result = results.get(code)
                status = "ready" if not result else "ok" if result["passed"] else "failed"
                icon = {"ready": "play_circle", "ok": "check_circle", "failed": "error"}[status]
                with col.container(key=f"probe-{status}-{code}"):
                    st.button(label, key=f"lab_{code}", on_click=run_experiments, args=(code,),
                              icon=f":material/{icon}:", help=question, width="stretch")
    if not results:
        st.info("Pro ukázku zásahu pravidel spusť scénář Chybějící citace. "
                "Uvidíš odmítnutí nepodloženého tvrzení i druhý pokus o otázku.")
        return
    label, question = experimenty.CASES[selected]
    result = results[selected]
    source = "Záznam pilotu" if selected in porovnani.SCENARIOS.values() else "Simulace"
    headline, report = st.columns([3, 1], vertical_alignment="center")
    headline.subheader(label)
    headline.caption(f"{source} · {question}")
    summary = {k: {"scenario": experimenty.CASES[k][0], **{field: value for field, value in r.items()
               if field in ("passed", "checks", "error")}} for k, r in results.items()}
    report.download_button("Protokol JSON", json.dumps(summary, ensure_ascii=False, indent=2),
                           file_name="experimenty.json", mime="application/json", icon=":material/download:")
    if "error" in result:
        st.error(f"Scénář se nepodařilo dokončit ({result['error']}). Zkontroluj vstupy a spusť ho znovu.")
        return
    for ok_column, (text, ok) in zip(st.columns(2), result["checks"]):
        if ok:
            ok_column.success(text, icon=":material/check_circle:")
        else:
            ok_column.error("Nesplněno · " + text, icon=":material/cancel:")
    # Otevřeme přímo rozhodující tah, ostatní zůstávají na časové ose.
    start = {"citace": 0, "staci": 2}.get(selected, 1)
    show_studio(result["state"], result["turns"], f"{source} · {label}", f"lab_view_{selected}",
                start=start, offline=True)


def map_page():
    record = visual_source()
    if not record:
        return
    state, turns, choice = record
    try:
        frames = mapa.map_frames(state, turns, KINDS)
    except ValueError as error:
        st.error(str(error))
        return
    if not any(frame["nodes"] for frame in frames):
        st.info("Rozhovor zatím neobsahuje žádné body záměru.")
        return
    view = visual_component("mapa", *((APP_DIR / name).read_text(encoding="utf-8") for name in MAP_FILES))
    view(data={"frames": frames, "source": choice}, key="mind_map")


def comparison_page():
    title, choices = st.columns([1, 2], vertical_alignment="center")
    title.title("Porovnání B a C")
    options = [*porovnani.SCENARIOS, "Vlastní JSON"]
    choice = choices.segmented_control("Scénář", options, default=options[0], required=True,
                                       label_visibility="collapsed", key="comparison_scenario")
    if choice == "Vlastní JSON":
        records = {}
        for mode, column in zip(("B", "C"), st.columns(2)):
            file = column.file_uploader(f"Export z režimu {mode}", type="json", max_upload_size=10,
                                        key=f"compare_file_{mode}")
            if file is None:
                continue
            try:
                record = load_record(file.getvalue())
            except ValueError:
                column.error("Neplatný soubor. Použij záznam stažený z aplikace.")
                continue
            if record["mode"] != mode:
                column.error(f"Tento soubor je z druhého režimu. Sem patří záznam {mode}.")
            elif not record["turns"]:
                column.error("Záznam neobsahuje žádné odpovědi.")
            else:
                records[mode] = record
        if len(records) != 2:
            st.caption("Nahraj dva rozhovory ideálně se stejným zadáním. Živý chat zůstane beze změny.")
            return
        b, c = records["B"], records["C"]
        source = "Vlastní záznamy"
        if b["model"] != c["model"]:
            st.warning("Záznamy uvádějí různé modely.")
            source += " · různé modely"
    else:
        try:
            b, c = (porovnani.pilot(mode, porovnani.SCENARIOS[choice]) for mode in ("B", "C"))
            if b["model"] != c["model"]:
                raise ValueError("Modely pilotu se neshodují.")
        except (OSError, ValueError, TypeError, KeyError):
            st.error("Ukázku se nepodařilo načíst ze složky pilot-codex. Zkus jiný scénář nebo vlastní JSON.")
            return
        source = f"Syntetický pilot · {choice}"
    try:
        frames = porovnani.compare(b, c)
    except (ValueError, KeyError, TypeError):
        st.error("Záznamy nemají úplné údaje pro porovnání.")
        return
    show_player(frames, "BC", source)
    if choice == "Vlastní JSON":
        st.caption("Tahy jsou spárované podle pořadí, závěrečné přehledy zvlášť. Odlišné vstupy uvidíš v obou sloupcích.")
    else:
        st.caption("Záznamy z 28. 11. 2026 · Stejný model a skriptované vstupy. "
                   "Ukázka porovnává postup obou režimů. Přehrávání nevolá model.")


def user_message_of(state, turn_index):
    """Zpráva uživatele, na kterou tah odpovídal (tah = jedna odpověď agenta), nebo None."""
    answers = [index for index, message in enumerate(state.messages) if message.role == "assistant"]
    if turn_index >= len(answers) or answers[turn_index] == 0:
        return None
    previous = state.messages[answers[turn_index] - 1]
    return previous.content if previous.role == "user" else None


def show_evolution(state):
    """Přehrávač: jak záměr vznikal tah po tahu, co se změnilo a kde zasáhla kontrola v kódu."""
    points = timeline_points(st.session_state.turns, state)
    if len(points) <= 2:
        st.caption("Vývoj se ukáže po první odpovědi agenta. Pak tu půjde projít rozhovor tah po tahu.")
        return
    labels = [point.label for point in points]
    # Krokovač místo posuvníku: kroky rozhovoru jsou diskrétní a vybraný krok jde čistě obarvit.
    choice = st.segmented_control("Okamžik rozhovoru", labels, default=labels[-1], key=path_key("evolution_point"))
    index = labels.index(choice) if choice in labels else len(labels) - 1  # odkliknutí = zpět na „Teď“
    point, before = points[index], points[index - 1].state if index else IntentState()
    counts = st.columns(3)
    for column, (label, statuses) in zip(counts, (("Potvrzeno", (Status.CONFIRMED,)),
                                                    ("Návrhy", (Status.PROPOSED,)), ("Otázky", (Status.OPEN,)))):
        current, previous = len(point.state.with_status(*statuses)), len(before.with_status(*statuses))
        column.metric(label, current, delta=current - previous or None, delta_color="off")
    if point.turn is not None:
        turn = st.session_state.turns[point.turn]
        branch_button(turn, point.turn + 1, "evo")
        message = user_message_of(state, point.turn)
        if message:
            with st.container(key=f"evo-said-{point.turn}"):
                st.caption(":material/person: Uživatel napsal")
                st.text(message)
        if turn["result"]:
            st.caption(f"Krok agenta: {strategy_label(point.state, turn['result'].action)}")
        for number, (label, details) in enumerate(turn_checks(turn["result"]) if turn["result"] else []):
            with st.container(key=f"guard-evo-{point.turn}-{number}"):
                st.caption(f":material/shield: {label}")
                for detail in details:
                    st.text(f"• {detail}")
    changes = diff_states(points[index - 1].state, point.state) if index else []
    st.markdown("#### Co se změnilo")
    if not changes:
        st.caption("Beze změny v bodech." if index else "Začátek rozhovoru, zatím žádné body.")
    for number, (icon, label, text) in enumerate(changes):
        with st.container(key=f"event-{icon.split('/')[-1].rstrip(':')}-evo-{number}"):
            st.caption(f"{icon} {label}")
            st.text(text)
    if point.label == "Teď" and point.turn is None and index > 1:
        st.caption("„Teď“ zahrnuje i akce v panelu po posledním tahu.")
    st.markdown("#### Mapa v tomto okamžiku")
    st.graphviz_chart(intent_map_dot(point.state), width="stretch")


def show_history(state):
    entries = history(state)
    if not entries:
        st.caption("Zatím prázdná. Objeví se tu každé potvrzení, úprava, odmítnutí i zásah kontrol.")
        return
    st.caption(f"{len(entries)} {plural(len(entries), 'událost', 'události', 'událostí')} · od nejnovější")
    with st.container(height=520, key="history"):
        for number, entry in enumerate(entries):
            # Jméno ikony v klíči (např. event-shield-3) dává CSS třídu pro zvýraznění zásahů kontrol.
            with st.container(key=f"event-{entry.icon.split('/')[-1].rstrip(':')}-{number}"):
                st.caption(f"{entry.icon} Tah {entry.turn} · {entry.label}")
                if entry.text:
                    st.text(entry.text)


def show_points(state, disabled):
    st.radio("Hloubka vedení", list(DEPTHS.values()), index=list(DEPTHS).index(state.depth),
             key=path_key("depth_choice"), horizontal=True, disabled=disabled, on_change=change_depth,
             help="Jak často agent shrne pokrok: stručně po 2, normálně po 3, podrobně po 5 tazích. "
                  "Potvrzení, úprava ani odmítnutí bodu model nevolají.")
    if not state.with_status(Status.PROPOSED, Status.CONFIRMED, Status.OPEN):
        st.caption("Body záměru se objeví tady, jak budeš psát. Návrhy agenta potvrdíš, upravíš, nebo odmítneš.")
    for status, title in ((Status.PROPOSED, "Návrhy k potvrzení"),
                          (Status.CONFIRMED, "Potvrzené body"), (Status.OPEN, "Otevřené body")):
        items = state.with_status(status)
        if not items:  # prázdné sekce jen přidávají šum
            continue
        st.markdown(f"#### {title} ({len(items)})")
        for item in items:
            show_item(item, disabled)
    gaps = missing_categories(state)
    if gaps and state.messages:
        st.markdown("#### Kontrola mezer")
        st.caption("O těchto oblastech přehled zatím mlčí. Doplň je v chatu, nebo rozhovor klidně ukonči."
                   if not state.finished else "O těchto oblastech závěrečný přehled mlčí.")
        for gap in gaps:
            st.text(f"• {gap}")
    inactive = state.with_status(Status.REJECTED, Status.REPLACED)
    if inactive:
        with st.expander(f"Odmítnuté a nahrazené ({len(inactive)})"):
            for item in inactive:
                label = "Odmítnuto" if item.status is Status.REJECTED else "Nahrazeno"
                st.caption(f"{label} · {item.id}")
                st.text(item.text)


def show_sidebar(state):
    mode = st.session_state.mode
    with st.sidebar:
        st.subheader("Relace pro vyhodnocení")
        st.radio("Režim", list(MODES.values()), index=list(MODES).index(mode), key="mode_choice",
                 on_change=change_mode, disabled=mode_locked() or not can_change(),
                 help="Volí se před první zprávou; po prvním volání modelu, i neúspěšném, se už nemění. "
                      "B slouží ke srovnání: stejný model, bez stavu a panelu.")
        st.text_input("Kód účastníka", key="participant", placeholder="např. P01", persist_state="session")
        st.text_input("Karta úlohy", key="card", placeholder="např. K1", persist_state="session")
        participant = st.session_state.participant
        st.download_button(
            "Stáhnout záznam (JSON)", key="export", mime="application/json",
            data=path_export(st.session_state.path_id, current_path()),
            file_name=export_file_name(mode, participant, f"varianta-{st.session_state.path_id}"
                                       if st.session_state.path_id else "brainstorming"),
        )
        if st.session_state.other_paths:
            st.download_button("Všechny cesty (ZIP)", key="export_paths", mime="application/zip",
                               data=paths_archive(), file_name=export_file_name(mode, participant, "varianty", "zip"))
            st.caption("JSON uloží aktivní cestu. ZIP obnoví celý strom včetně názvů a vítěze.")
        st.caption("Záznam obsahuje celý rozhovor. Před sdílením ověř souhlas a odstraň osobní údaje. "
                   "Do Gitu patří jen anonymizované výsledky.")

        st.divider()
        st.subheader("Tato relace")
        if STORY_PAGE is not None:
            st.page_link(STORY_PAGE, label="Příběh nápadu a PDF", icon=":material/auto_stories:", disabled=busy())
        if st.button("Prezentační režim", key="present_sidebar", icon=":material/slideshow:", disabled=busy()):
            show_presentation()
        st.caption("Přehraj tento rozhovor nebo JSON bez přepsání relace a bez volání modelu.")
        calls = st.session_state.model.calls
        turns, count, seconds = st.columns(3)
        turns.metric("Tahy", len(st.session_state.turns))
        count.metric("Volání", len(calls))
        seconds.metric("Čas modelu", f"{sum(call['elapsed_seconds'] for call in calls):.0f} s")
        st.caption("Relace žije jen v paměti serveru. Obnovením stránky o ni přijdeš; "
                   "záznam si proto průběžně stahuj.")
        if st.session_state.restored_from is not None:
            st.caption("Navázáno na uložený záznam:")
            st.text(st.session_state.restored_from["file"])

        if fresh_session():
            st.divider()
            st.subheader("Obnovit relaci")
            upload = st.file_uploader("Rozhovor (JSON) nebo celý strom (ZIP)", type=["json", "zip"], key="import_file")
            st.button("Načíst záznam", key="import", on_click=import_record, args=(upload,),
                      disabled=upload is None)
            st.caption("Naváže na rozhovor po obnovení stránky nebo restartu serveru. "
                       "Jde jen do prázdné relace; v exportu zůstane poznamenané, odkud relace pochází.")


def restore_after_reload():
    # Hot reload nechá v session_state staré třídy i enumy; Pydantic je odmítá.
    if not isinstance(st.session_state.intent, IntentState):
        restored = IntentState.model_validate_json(st.session_state.intent.model_dump_json())
        restored.restore_answer_links()
        # První kliknutí na Stačí mohlo sestavit přehled ještě ze starého stavu (jen C; v B ho píše model).
        if st.session_state.mode == "C" and restored.finished and restored.messages:
            overview = render_overview(restored)
            restored.messages[-1].content = overview
            result = st.session_state.turns[-1]["result"]
            result.message = result.action.text = overview
        st.session_state.intent = restored
    expected = MODELS[st.session_state.mode]
    if not isinstance(st.session_state.model, expected):
        previous = st.session_state.model
        st.session_state.model = expected(model=previous.model, timeout=previous.timeout)
        st.session_state.model.calls = previous.calls


def main():
    if st.get_option("runner.fastReruns"):
        st.error("Spusť aplikaci ze složky brainstorming-agent nebo vypni runner.fastReruns. "
                 "Běžící volání Codexu se nesmí překrývat s úpravou bodů.")
        st.code("python -m streamlit run app.py --runner.fastReruns false --server.address 127.0.0.1")
        st.stop()

    if "intent" not in st.session_state:
        # shortcut: stav žije jen v paměti; pro sběr dat slouží export záznamu.
        st.session_state.intent = IntentState()
        st.session_state.model = CodexModel(model=MODEL_NAME, timeout=TIMEOUT)
        st.session_state.turns = []
        st.session_state.pending = None
        st.session_state.action_error = None
        st.session_state.failed_message = None
    # Relace založené starší verzí aplikace tyto klíče ještě nemají.
    for key, default in (("mode", "C"), ("pending_stop", False), ("participant", ""), ("card", ""),
                         ("restored_from", None), ("last_action", None),
                         ("path_id", 0), ("routes", {0: {}}), ("other_paths", {}), ("path_names", {}), ("winner", None)):
        if key not in st.session_state:
            st.session_state[key] = default
    restore_after_reload()

    state = st.session_state.intent
    mode = st.session_state.mode
    pending, pending_stop = st.session_state.pending, st.session_state.pending_stop
    disabled = busy() or state.finished

    brand, actions = st.columns([2, 1], vertical_alignment="center")
    with brand:
        st.title("Brainstorming agent")
        depth = f" · hloubka {DEPTHS[state.depth]}" if mode == "C" else ""
        st.caption(f"Režim {mode}{depth} · {st.session_state.model.model}")
    with actions:
        new, stop = st.columns([3, 2])
        new.button("Nový rozhovor", key="new", on_click=new_conversation, icon=":material/add:",
                   disabled=(not state.finished and not st.session_state.other_paths) or busy(), width="stretch")
        stop_help = (f"Ukončí rozhovor a sestaví přehled z potvrzených bodů, bez volání modelu. Totéž dělá "
                     f"samostatný příkaz {STOP_COMMAND}. Běžící odpověď nepřeruší."
                     if mode == "C" else
                     f"Požádá model o závěrečný přehled a rozhovor ukončí. Totéž dělá příkaz {STOP_COMMAND}.")
        stop.button("Stačí", key="stop", type="primary", on_click=stop_conversation, icon=":material/flag:",
                    disabled=disabled, help=stop_help, width="stretch")
    show_paths()
    if mode == "C" and not state.finished and state.messages:
        left_out = [f"{count} {plural(count, *forms)}" for count, forms in (
            (len(state.with_status(Status.PROPOSED)), ("návrh", "návrhy", "návrhů")),
            (len(state.askable()), ("otevřený bod", "otevřené body", "otevřených bodů")),
        ) if count]
        if left_out:
            with st.container(key="stop-hint"):
                st.caption(f"Kdybys teď skončil(a), mimo dohodu by zůstalo: {' a '.join(left_out)}.")
    if state.finished:
        st.success("Rozhovor je ukončený. Přehled je dole v chatu; body už se nemění.")
        overview = state.messages[-1].content if state.messages and state.messages[-1].role == "assistant" else ""
        if overview:
            participant = st.session_state.participant
            plain, evidence, _ = st.columns([1, 1, 2])
            plain.download_button("Stáhnout přehled", key="overview_download", data=overview,
                                  mime="text/markdown", icon=":material/download:",
                                  file_name=export_file_name(mode, participant, "prehled", "md"))
            if mode == "C":  # citace existují jen ve stavu režimu C
                evidence.download_button("Přehled s citacemi", key="evidence_download", data=render_evidence(state),
                                         mime="text/markdown", icon=":material/format_quote:",
                                         help="U každého potvrzeného bodu citace, o kterou se opírá.",
                                         file_name=export_file_name(mode, participant, "prehled-citace", "md"))
            with st.expander("Zkopírovat přehled", icon=":material/content_copy:"):
                st.code(overview, language=None, wrap_lines=True)
    if st.session_state.action_error:
        st.error("Akce neproběhla.")
        st.text(st.session_state.action_error)
    if st.session_state.failed_message:
        st.caption("Nezpracovaná zpráva (můžeš ji zkopírovat a odeslat znovu):")
        st.text(st.session_state.failed_message)
    show_sidebar(state)

    chat, panel = st.columns([3, 2], gap="large")
    with chat:
        st.markdown("#### Rozhovor")
        if not state.messages and pending is None:
            with st.container(key="empty-state"):
                st.image(str(APP_DIR / "uvod.svg"), width="stretch")
                st.markdown("### Co chceš vymyslet?")
                st.caption("Nemusíš mít jasno, klidně odpověz „nevím“. Agent se ptá vždy jen na jednu věc "
                           "a řekne, proč se ptá.")
                for number, (starter, icon) in enumerate(zip(STARTERS, STARTER_ICONS)):
                    st.button(starter, key=f"starter_{number}", on_click=send_starter, args=(starter,),
                              icon=icon, disabled=disabled, width="stretch")
                if mode == "C" and ABOUT_PAGE is not None:
                    with st.container(horizontal=True, vertical_alignment="center"):
                        st.button("Vyzkoušet odbočení", icon=":material/alt_route:", key="demo_fork",
                                  on_click=demo_branch, disabled=not fresh_session(),
                                  help="Otevře uložený pilot s evidencí knih po prvním tahu, bez volání modelu.")
                        st.page_link(ABOUT_PAGE, label="Jak agent funguje", icon=":material/arrow_forward:")
        turns = enumerate(st.session_state.turns, 1)
        for index, message in enumerate(state.messages):
            with st.chat_message(message.role, avatar=AVATARS[message.role]):
                number_turn, turn = next(turns) if message.role == "assistant" else (None, None)
                result = turn["result"] if turn else None
                if result is not None:
                    st.badge(strategy_label(state, result.action), color="violet")
                st.text(message.content)
                for number, option in enumerate(message.options, 1):
                    st.text(f"{number}. {option}")
                if result is not None:
                    if message.options and index == len(state.messages) - 1 and not state.finished:
                        show_picks(state, index, message.options, result.action.target, disabled)
                    if result.action.kind == ActionKind.ASK and result.action.what_changes.strip():
                        with st.container(key=f"why-{index}"):
                            st.caption("Proč se ptám:")
                            st.text(result.action.what_changes)
                    if message.recommendation:
                        st.caption("Doporučení · není součástí dohody")
                        st.text(message.recommendation)
                    for number, (label, details) in enumerate(turn_checks(result)):
                        with st.container(key=f"guard-{index}-{number}"):
                            st.caption(f":material/shield: {label}")
                            for detail in details:
                                st.text(f"• {detail}")
                if turn is not None:
                    calls = turn["calls"]
                    seconds = sum(call["elapsed_seconds"] for call in calls)
                    with st.container(horizontal=True, vertical_alignment="center"):
                        st.caption(f"Codex: {len(calls)} volání · {seconds:.1f} s", width="content")
                        if mode == "C":
                            if st.button("Rentgen", key=f"inspect_{number_turn}", icon=":material/biotech:",
                                         disabled=busy(), help="Ukázat návrh, kontroly a výsledek tohoto tahu"):
                                inspect_turn(number_turn)
                            branch_button(turn, number_turn, "chat")
                    errors = [call["status"] for call in calls if call["status"] != "ok"]
                    if errors:
                        st.warning("Volání Codexu selhalo. Toto je náhradní shrnutí ze stavu, "
                                   "ne úspěšná odpověď modelu. Zpráva nemusí být zpracovaná. "
                                   "Ověř přihlášení a limity; ukončit můžeš tlačítkem Stačí.")
                        st.text(", ".join(errors))
            active = st.session_state.path_id
            if (active and message.role == "assistant"
                    and number_turn == st.session_state.routes[active]["after_turn"]):
                with st.container(key="route-marker"):
                    st.caption(f":material/alt_route: Tady začíná {varianty.label(active)}")
        thinking = None
        if pending is not None:
            with st.chat_message("user", avatar=AVATARS["user"]):
                st.text(pending)
        if pending is not None or pending_stop:
            # Odpověď se „píše“ v bublině agenta tam, kde se objeví; vyplní se až na konci běhu skriptu.
            thinking = st.chat_message("assistant", avatar=AVATARS["assistant"])
        elif state.messages and not state.finished:
            with st.container(horizontal=True, key="quick-replies"):
                for number, reply in enumerate(QUICK_REPLIES):
                    st.button(reply, key=f"quick_{number}", on_click=send_quick, args=(reply,),
                              disabled=disabled, width="content")
        st.chat_input("Napiš nápad nebo odpověď…", key="chat_prompt", disabled=disabled,
                      on_submit=submit_message)

    with panel:
        if mode == "C":
            show_panel(state, disabled)
        else:
            st.subheader("Režim B")
            st.info("Srovnávací režim: stejný model s původním promptem, ale bez panelu bodů, "
                    "bez kontrol v kódu a bez shrnutí z kódu. Závěrečný přehled po Stačí napíše model.")

    if pending is not None or pending_stop:
        note = "nejvýš jedna oprava" if mode == "C" else "bez opravy"
        with thinking, st.spinner(f"Přemýšlím… (až {st.session_state.model.timeout:.0f} s na pokus, {note})"):
            complete_turn(pending or "", stop=pending_stop)
        st.session_state.pending = None
        st.session_state.pending_stop = False
        st.rerun()


def run():
    """Vstupní bod: navigace nahoře; agent je výchozí stránka, ostatní stránky model nevolají."""
    st.set_page_config(page_title="Brainstorming agent", page_icon="💡", layout="wide")
    st.html(ui_theme.CSS)  # jednotný vzhled na všech stránkách
    st.html(APP_DIR / "studio.css")
    global ABOUT_PAGE, MAP_PAGE, STORY_PAGE
    STORY_PAGE = st.Page(story_page, title="Příběh nápadu", icon=":material/auto_stories:", url_path="pribeh")
    MAP_PAGE = st.Page(map_page, title="Mapa myšlenek", icon=":material/hub:", url_path="mapa")
    ABOUT_PAGE = st.Page(stranky.about_page, title="Jak to funguje", icon=":material/schema:",
                         url_path="jak-to-funguje")
    st.navigation([
        st.Page(main, title="Agent", icon=":material/forum:", default=True),
        STORY_PAGE,
        st.Page(studio_page, title="Živé studio", icon=":material/monitoring:", url_path="studio"),
        st.Page(lab_page, title="Laboratoř", icon=":material/science:", url_path="laborator"),
        MAP_PAGE,
        st.Page(comparison_page, title="Porovnání B a C", icon=":material/compare:", url_path="porovnani"),
        ABOUT_PAGE,
        st.Page(stranky.results_page, title="Výsledky pilotů", icon=":material/insights:", url_path="vysledky"),
    ], position="top").run()


if __name__ == "__main__":
    run()
