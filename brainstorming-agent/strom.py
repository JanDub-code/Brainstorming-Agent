"""Strom cest režimu C. ZIP obsahuje i nadále samostatně čitelné JSON záznamy."""
import io
import json
import math
from html import escape
import zipfile
import zlib

from pydantic import BaseModel, ConfigDict, Field

import varianty
from state import IntentState


class Metadata(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: int = 1
    active: int = 0
    winner: int | None = None
    names: list[str] = Field(default_factory=list)
    synthetic: bool = False


class Resume(BaseModel):
    action_error: str | None = None
    failed_message: str | None = None
    undo: IntentState | None = None
    label: str | None = None


def filename(number):
    return f"varianta-{number}.json" if number else "original.json"


def pack(paths, meta, export):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for i, path in sorted(paths.items()):
            record = json.loads(export(i, path))
            if not i:
                record["tree"] = meta.model_dump()
            undo = path["last_action"] or {}
            record["resume"] = Resume(action_error=path["action_error"], failed_message=path["failed_message"],
                                      undo=undo.get("state"), label=undo.get("label")).model_dump(mode="json")
            archive.writestr(filename(i), json.dumps(record, ensure_ascii=False))
    return buffer.getvalue()


def _validate_parts(parts):
    state = parts["state"]
    if parts["mode"] != "C" or not parts["turns"] or state.turn != len(parts["turns"]):
        raise ValueError
    if not math.isfinite(parts["timeout"]) or parts["timeout"] <= 0:
        raise ValueError
    if len({item.id for item in state.items}) != len(state.items):
        raise ValueError
    if state.finished != (parts["turns"][-1]["result"].action.kind == "konec"):
        raise ValueError
    for calls in [parts["calls"], *(t["calls"] for t in parts["turns"])]:
        for call in calls:
            elapsed = call["elapsed_seconds"]
            if not isinstance(call["status"], str) or type(elapsed) not in (int, float) or not math.isfinite(elapsed):
                raise ValueError


def _validate_edge(paths, i, edge):
    parent, after = edge["parent"], edge["after_turn"]
    if type(parent) is not int or type(after) is not int or not 0 <= parent < i:
        raise ValueError
    a, b = paths[parent], paths[i]
    if not 1 <= after <= min(len(a["turns"]), len(b["turns"])):
        raise ValueError
    if a["turns"][:after] != b["turns"][:after]:
        raise ValueError
    for p in (a, b):
        varianty.fork(p["state"], p["turns"], p["calls"], after)
    size = a["turns"][after - 1]["checkpoint"]["calls"]
    if a["calls"][:size] != b["calls"][:size]:
        raise ValueError


def unpack(raw, load_record):
    """Nejdřív prověří celý archiv v paměti. Při chybě nevrací částečnou obnovu."""
    try:
        paths, routes = {}, {0: {}}
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            files = archive.infolist()
            if (not files or sum(f.file_size for f in files) > 64 * 1024**2
                    or sorted(f.filename for f in files) != sorted(filename(i) for i in range(len(files)))):
                raise ValueError
            for i in range(len(files)):
                data = archive.read(filename(i))
                record = json.loads(data)
                parts = load_record(data)
                _validate_parts(parts)
                if i == 0:
                    # Staré archivy neměly aktivní cestu ani vlastní názvy.
                    meta = Metadata.model_validate(record.get("tree", {"names": [""] * len(files)}))
                    if (meta.version != 1 or len(meta.names) != len(files) or not 0 <= meta.active < len(files)
                            or (meta.winner is not None and not 0 <= meta.winner < len(files))
                            or any(len(name) > 32 or (name and not name.isprintable()) for name in meta.names)
                            or "branch" in record):
                        raise ValueError
                else:
                    branch = record["branch"]
                    if type(branch["id"]) is not int or branch["id"] != i:
                        raise ValueError
                    routes[i] = {key: branch[key] for key in ("parent", "after_turn")}
                resume = Resume.model_validate(record.get("resume", {}))
                if (resume.undo is None) != (resume.label is None):
                    raise ValueError
                if resume.undo and (resume.undo.messages != parts["state"].messages
                                    or resume.undo.turn != parts["state"].turn or resume.undo.finished):
                    raise ValueError
                paths[i] = {**parts, "resume": resume}
                if i:
                    _validate_edge(paths, i, routes[i])
        return paths, routes, meta
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError, RecursionError,
            RuntimeError, EOFError, OSError, zipfile.BadZipFile, zlib.error) as error:
        raise ValueError("Strom nelze načíst. Vyber úplný ZIP z aplikace do 64 MB po rozbalení.") from error


def common_turn(routes, a, b):
    """Nejpozdější zaručeně společný tah. Odbočit lze i před vznikem rodičovské větve."""
    splits = []
    while a != b:
        if a < b:
            a, b = b, a
        splits.append(routes[a]["after_turn"])
        a = routes[a]["parent"]
    return min(splits)


def diagram(routes, paths, meta):
    """Souřadnice větví se řídí jejich původem, popisky pocházejí i z nahraného souboru."""
    children = {i: [] for i in routes}
    depth = {0: 0}
    for i, edge in routes.items():
        if i:
            parent = edge["parent"]
            children[parent].append(i)
            depth[i] = depth[parent] + 1
    # Každý list má vlastní řádek, rodič leží uprostřed mezi krajními dětmi.
    stack, order = [0], []
    while stack:
        node = stack.pop()
        order.append(node)
        stack.extend(children[node])
    rows = {}
    leaves = 0
    for i in reversed(order):
        kids = children[i]
        if kids:
            rows[i] = (rows[kids[0]] + rows[kids[-1]]) / 2
        else:
            rows[i] = leaves
            leaves += 1
    width, height = 300 + 350 * max(depth.values()), 40 + leaves * 122
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
           f'viewBox="0 0 {width} {height}" font-family="Segoe UI, sans-serif">',
           '<rect width="100%" height="100%" fill="#091726" rx="14"/>']
    for i, edge in routes.items():
        x, y = 24 + 350 * depth[i], 81 + 122 * rows[i]
        if i:
            py = 81 + 122 * rows[edge["parent"]]
            svg.append(f'<path d="M{x-98} {py} C{x-45} {py} {x-65} {y} {x} {y}" '
                       'stroke="#7694b9" stroke-width="2" fill="none"/>')
        selected = i == meta.active
        color = "#68e7bc" if selected else "#afa7ff"
        path = paths[i]
        count = len(path["turns"])
        title = escape(meta.names[i] or varianty.label(i))
        status = "Ukončeno" if path["intent"].finished else "Otevřeno"
        origin = f'Po tahu {edge["after_turn"]}' if i else "Začátek"
        badge = ("★ Vítěz" if meta.winner == i else "") + ("  ● Aktivní" if selected else "")
        lines = [title] if len(meta.names[i]) <= 22 else [escape(meta.names[i][:22]), escape(meta.names[i][22:])]
        svg.append(f'<g data-path="{i}" transform="translate({x} {y})" role="button" tabindex="0" '
                   f'aria-label="{title}, {status}, tahů {count}"><title>{title}</title>'
                   f'<rect x="0" y="-52" width="252" height="104" rx="14" fill="{"#10373d" if selected else "#132940"}" '
                   f'stroke="{color}" stroke-width="{2 if selected else 1}"/>'
                   f'<text x="15" y="-30" font-size="13" fill="{color}">{origin}</text>'
                   f'<text x="237" y="-30" text-anchor="end" font-size="13" fill="#ffce80">{badge}</text>')
        for n, line in enumerate(lines):
            svg.append(f'<text x="15" y="{-5 + n * 18}" font-size="16" font-weight="600" fill="white">{line}</text>')
        svg.append(f'<text x="15" y="37" font-size="13" fill="#b9cddd">{status} · Tahy {count} · Cesta {i}</text></g>')
    return "".join(svg) + "</svg>"
