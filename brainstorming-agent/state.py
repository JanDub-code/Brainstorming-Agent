"""Stav záměru, který vede aplikace, ne model.

Bod se stane potvrzeným jen dvěma cestami:
  1. akcí uživatele v rozhraní (confirm / edit / add_confirmed bez citace),
  2. jeho doslovnou citací, kterou před zápisem ověří delta.py.
Model k těmto metodám nemá přístup; posílá jen návrh změny (StateDelta).
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field


class Status(StrEnum):
    CONFIRMED = "potvrzeno"
    PROPOSED = "navrh"
    OPEN = "otevrene"
    REJECTED = "odmitnuto"
    REPLACED = "nahrazeno"


class Origin(StrEnum):
    USER = "uzivatel"
    MODEL = "model"


class Kind(StrEnum):
    INTENT = "zamer"
    DIRECTION = "smer"
    CONSTRAINT = "omezeni"
    STEP = "krok"
    SUCCESS = "kriterium"   # podle čeho uživatel pozná dobrý výsledek (L3 s. 36)
    OTHER = "jine"


class Depth(StrEnum):
    BRIEF = "strucne"
    NORMAL = "normalne"
    DETAILED = "podrobne"


class Focus(StrEnum):
    EXPLORE = "explore"
    CHALLENGE = "challenge"
    REFINE = "refine"


# Kolik tahů agenta smí proběhnout, než musí přijít průběžné shrnutí.
QUESTIONS_BEFORE_SUMMARY = {Depth.BRIEF: 2, Depth.NORMAL: 3, Depth.DETAILED: 5}
# Kolik tahů po sobě bez změny od uživatele znamená „chybějící pokrok“.
STALL_LIMIT = 2
STOP_COMMAND = "/staci"

ACTIVE = (Status.CONFIRMED, Status.PROPOSED, Status.OPEN)


class InvalidTransition(ValueError):
    """Změna stavu, kterou pravidla nedovolují."""


def normalize(text: str) -> str:
    # NFC: stejná diakritika může přijít složená (é) i rozložená (e + ´); obojí je totéž slovo.
    return unicodedata.normalize("NFC", re.sub(r"\s+", " ", text).strip().casefold())


class Item(BaseModel):
    id: str
    text: str
    kind: Kind = Kind.OTHER
    status: Status
    origin: Origin
    quote: str | None = None        # doslovná citace uživatele, o kterou se potvrzení opírá
    created_turn: int = 0
    updated_turn: int = 0
    replaced_by: str | None = None
    answers: str | None = None      # id otázky, na kterou návrh nebo potvrzený bod odpovídá
    replaces: str | None = None     # bod k nahrazení až po potvrzení tohoto návrhu
    asked: int = 0                  # kolikrát se agent na otevřený bod zeptal
    offered: int = 0                # kolikrát k němu nabídl možnosti
    dont_know: bool = False
    skipped: bool = False
    focus: Focus | None = Field(default=None, exclude_if=lambda v: v is None)
    depends_on: list[str] = Field(default_factory=list, exclude_if=lambda v: not v)
    review: bool = Field(default=False, exclude_if=lambda v: not v)

    @property
    def unknown_assumption(self) -> bool:
        return self.focus == Focus.CHALLENGE and self.dont_know


class Event(BaseModel):
    turn: int
    op: str
    item_id: str | None = None
    detail: str = ""


class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str
    options: list[str] = Field(default_factory=list)  # nabídnuté možnosti ve zobrazeném pořadí
    recommendation: str | None = Field(default=None, exclude_if=lambda v: v is None)


class IntentState(BaseModel):
    items: list[Item] = Field(default_factory=list)
    turn: int = 0
    stalled_turns: int = 0
    turns_since_summary: int = 0
    progress_this_turn: bool = False
    stop_requested: bool = False
    finished: bool = False
    depth: Depth = Depth.NORMAL
    log: list[Event] = Field(default_factory=list)
    messages: list[Message] = Field(default_factory=list)
    next_id: int = 1

    # --- čtení -----------------------------------------------------------

    def find(self, item_id: str | None) -> Item | None:
        return next((i for i in self.items if i.id == item_id), None)

    def get(self, item_id: str) -> Item:
        item = self.find(item_id)
        if item is None:
            raise InvalidTransition(f"Neznámý bod {item_id!r}.")
        return item

    def with_status(self, *statuses: Status) -> list[Item]:
        return [i for i in self.items if i.status in statuses]

    def askable(self) -> list[Item]:
        return [i for i in self.items if i.status is Status.OPEN and not i.skipped]

    def decisions(self) -> dict[str, Item]:
        """Vazba míří na otázku, ne na první z jejích případně více odpovědí."""
        return {i.answers or i.id: i for i in self.with_status(Status.CONFIRMED)}

    def blockers(self, point: Item) -> list[str]:
        resolved = self.decisions()
        return [key for key in point.depends_on if key not in resolved]

    def ready_point_ids(self) -> list[str]:
        points = self.askable()
        resolved = self.decisions()
        impact = Counter(key for p in points for key in p.depends_on)
        ready = [p for p in points if all(key in resolved for key in p.depends_on)
                 and not p.unknown_assumption and not (p.offered and (p.asked or p.dont_know))]
        ready.sort(key=lambda p: (impact[p.id], p.focus == Focus.CHALLENGE), reverse=True)
        return [p.id for p in ready]

    def find_by_text(self, text: str, *statuses: Status) -> Item | None:
        wanted = normalize(text)
        return next((i for i in self.with_status(*statuses) if normalize(i.text) == wanted), None)

    # --- zápis: vnitřní pomůcky -----------------------------------------

    def _event(self, op: str, item: Item | None = None, detail: str = "") -> None:
        self.log.append(Event(turn=self.turn, op=op, item_id=item.id if item else None, detail=detail))

    def _new(self, text: str, kind: Kind, status: Status, origin: Origin,
             quote: str | None = None, answers: str | None = None, replaces: str | None = None) -> Item:
        text = text.strip()
        if not text:
            raise InvalidTransition("Bod nesmí být prázdný.")
        item = Item(id=f"b{self.next_id}", text=text, kind=kind, status=status, origin=origin,
                    quote=quote, answers=answers, replaces=replaces,
                    created_turn=self.turn, updated_turn=self.turn)
        self.next_id += 1
        self.items.append(item)
        self._event(f"pridano:{status.value}", item, text)
        return item

    def _set(self, item: Item, status: Status, detail: str = "") -> None:
        item.status = status
        item.updated_turn = self.turn
        self._event(status.value, item, detail)

    def _replace(self, old: Item, new: Item) -> None:
        new.answers = old.id if old.status is Status.OPEN else old.answers
        if old.status is Status.CONFIRMED:
            self._review_dependents(old, new)
        self._record_replacement(old, new)

    def _review_dependents(self, changed: Item, successor: Item | None = None) -> None:
        root = changed.answers or changed.id
        affected = {root}
        same = successor is not None and normalize(changed.text) == normalize(successor.text)
        detail = f"po změně bodu {changed.id}"
        # Otázka smí záviset jen na starších otázkách. Průchod v pořadí vzniku pokryje i další patra.
        for point in self.items:
            if affected.isdisjoint(point.depends_on):
                continue
            if changed.id in point.depends_on:
                # Samostatný fakt na rozdíl od odpovědi nemá otázku, která by se mohla znovu otevřít.
                if successor is not None:
                    point.depends_on[point.depends_on.index(changed.id)] = successor.id
                elif changed.status is Status.REJECTED:
                    point.depends_on.remove(changed.id)
            if same or point.status is not Status.REPLACED:
                continue
            affected.add(point.id)
            self._reopen_question(point, detail)
        affected.remove(root)
        for answer in self.with_status(Status.CONFIRMED):
            if answer.answers in affected:
                answer.review = True
                answer.replaces = answer.quote = None
                self._set(answer, Status.PROPOSED, detail)

    def _record_replacement(self, old: Item, new: Item) -> None:
        old.replaced_by = new.id
        self._set(old, Status.REPLACED, f"nahrazeno bodem {new.id}")

    def _resolve_answered(self, item: Item) -> None:
        """Potvrzená odpověď uzavírá svůj otevřený bod."""
        target = self.find(item.answers)
        if target is not None and target.status is Status.OPEN:
            self._replace(target, item)

    def _reopen_question(self, point: Item, detail: str) -> None:
        point.replaced_by = None
        self._set(point, Status.OPEN, detail)

    def _replacement_target(self, item_id: str | None) -> Item | None:
        if item_id is None:
            return None
        target = self.get(item_id)
        if target.status not in (Status.CONFIRMED, Status.PROPOSED):
            raise InvalidTransition(f"Bod {item_id} už není návrh ani potvrzený bod k nahrazení.")
        return target

    @staticmethod
    def _replacement_end(item: Item | None, items: dict[str, Item], seen: set[str]) -> Item | None:
        while item is not None and item.status is Status.REPLACED and item.id not in seen:
            seen.add(item.id)
            item = items.get(item.replaced_by or "")
        return item

    def _answer_candidates(self, items: dict[str, Item]) -> dict[str, set[str]]:
        point_ids = {event.item_id for event in self.log if event.item_id is not None
                     and event.item_id in items and event.op == f"pridano:{Status.OPEN.value}"}
        candidates: dict[str, set[str]] = {}
        visited: dict[str, set[str]] = {}
        for source in self.with_status(Status.REPLACED):
            point_id = source.id if source.id in point_ids else source.answers
            if point_id is None or point_id not in point_ids:
                continue
            item = self._replacement_end(source, items, visited.setdefault(point_id, set()))
            if item is not None and item.status in (Status.CONFIRMED, Status.REJECTED):
                candidates.setdefault(item.id, set()).add(point_id)
        return candidates

    def _reconcile_rejected_answers(self, items: dict[str, Item], candidates: dict[str, set[str]],
                                    rejected: list[Item], detail: str) -> None:
        affected: set[str] = set()
        for answer in rejected:
            affected.update(candidates.get(answer.id, ()))
            if answer.answers is not None:
                affected.add(answer.answers)
        if not affected:
            return

        from_history: dict[str, str] = {}
        confirmed: dict[str, str] = {}
        for answer in self.with_status(Status.CONFIRMED):
            for point_id in candidates.get(answer.id, ()):
                from_history.setdefault(point_id, answer.id)
            if answer.answers is not None:
                confirmed.setdefault(answer.answers, answer.id)

        for point in self.with_status(Status.REPLACED):
            if point.id not in affected:
                continue
            current = self._replacement_end(point, items, set())
            if current is not None and current.status is Status.CONFIRMED:
                continue
            remaining = confirmed.get(point.id) or from_history.get(point.id)
            if remaining is None:
                self._reopen_question(point, detail)
            else:
                point.replaced_by = remaining

    def restore_answer_links(self) -> None:
        """Při reloadu obnoví jednoznačné vazby a opraví stav jejich otázek."""
        items = {item.id: item for item in self.items}
        candidates = self._answer_candidates(items)
        previously_confirmed = {event.item_id for event in self.log if event.op in (
            Status.CONFIRMED.value, f"pridano:{Status.CONFIRMED.value}",
        )}
        rejected = [item for item in self.with_status(Status.REJECTED) if item.id in previously_confirmed]
        for answer_id, point_ids in candidates.items():
            answer = items[answer_id]
            # Znovuotevřená otázka ztratila dopředný odkaz na odmítnutou odpověď.
            if answer.status is not Status.CONFIRMED:
                continue
            if answer.answers is None and len(point_ids) == 1:
                answer.answers = next(iter(point_ids))
            for point_id in sorted(point_ids):
                point = items[point_id]
                if point.status is Status.OPEN:
                    self._record_replacement(point, answer)
        self._reconcile_rejected_answers(items, candidates, rejected, "po obnově nezbyla potvrzená odpověď")

    # --- zápis: potvrzené body (jen uživatel nebo ověřená citace) --------

    def add_confirmed(self, text: str, kind: Kind = Kind.OTHER, quote: str | None = None,
                      replaces: str | None = None) -> Item:
        target = None
        if replaces is None:
            existing = self.find_by_text(text, Status.CONFIRMED)
            if existing is not None:
                return existing  # totéž už potvrzené je; není to pokrok
        else:
            target = self.get(replaces)
            if target.status not in ACTIVE:
                raise InvalidTransition(f"Bod {replaces} už není aktivní, nelze ho nahradit.")
        item = self._new(text, kind, Status.CONFIRMED, Origin.USER, quote=quote)
        if target is not None:
            self._replace(target, item)
            self._resolve_answered(item)
        self.progress_this_turn = True
        return item

    def confirm(self, item_id: str, quote: str | None = None) -> Item:
        item = self.get(item_id)
        if item.status is not Status.PROPOSED:
            raise InvalidTransition(f"Potvrdit lze jen návrh; bod {item_id} je {item.status.value}.")
        target = self._replacement_target(item.replaces)
        if quote is not None:
            item.quote = quote
        item.review = False
        self._set(item, Status.CONFIRMED)
        if target is not None:
            self._replace(target, item)
        self._resolve_answered(item)
        self.progress_this_turn = True
        return item

    def edit(self, item_id: str, new_text: str) -> Item:
        item = self.get(item_id)
        if item.status not in (Status.PROPOSED, Status.CONFIRMED):
            raise InvalidTransition(f"Upravit lze návrh nebo potvrzený bod; {item_id} je {item.status.value}.")
        new_text = new_text.strip()
        if not new_text:
            raise InvalidTransition("Bod nesmí být prázdný.")
        target = self._replacement_target(item.replaces) if item.status is Status.PROPOSED else None
        old_text, item.text, item.origin = item.text, new_text, Origin.USER
        item.review = False
        if new_text != old_text:
            item.quote = None
            if item.status is Status.CONFIRMED and normalize(new_text) != normalize(old_text):
                self._review_dependents(item)
        self._set(item, Status.CONFIRMED, f"upraveno z: {old_text}")
        if target is not None:
            self._replace(target, item)
        self._resolve_answered(item)
        self.progress_this_turn = True
        return item

    def reject(self, item_id: str, quote: str | None = None) -> Item:
        item = self.get(item_id)
        if item.status not in (Status.PROPOSED, Status.CONFIRMED):
            raise InvalidTransition(f"Odmítnout lze návrh nebo potvrzený bod; {item_id} je {item.status.value}.")
        was_confirmed = item.status is Status.CONFIRMED
        if quote is not None:
            item.quote = quote
        self._set(item, Status.REJECTED)
        if was_confirmed:
            self._review_dependents(item)
            items = {other.id: other for other in self.items}
            self._reconcile_rejected_answers(items, self._answer_candidates(items), [item],
                                             f"odmítnuta poslední odpověď {item.id}")
        self.progress_this_turn = True
        return item

    # --- zápis: otevřené body a návrhy (smí i model přes delta.py) -------

    def add_proposal(self, text: str, kind: Kind = Kind.OTHER, answers: str | None = None,
                     replaces: str | None = None) -> Item:
        if self.find_by_text(text, Status.REJECTED) is not None:
            raise InvalidTransition(f"Návrh „{text.strip()}“ už uživatel odmítl.")
        if answers is not None and replaces is not None:
            raise InvalidTransition("Návrh může mít jen jednu vazbu: answers, nebo replaces.")
        if answers is not None:
            point = self._open(answers)
            if self.blockers(point) or point.unknown_assumption:
                raise InvalidTransition(f"K bodu {answers} zatím nelze nabízet řešení, chybí ověření předpokladu.")
        self._replacement_target(replaces)

        if answers is None and replaces is None:
            existing = self.find_by_text(text, *ACTIVE)
            if existing is not None:
                return existing
        else:
            matches = [i for i in self.with_status(Status.PROPOSED)
                       if normalize(i.text) == normalize(text) and i.id != replaces]
            for item in matches:
                if (item.answers, item.replaces) == (answers, replaces):
                    return item
            for item in matches:
                if item.answers is None and item.replaces is None:
                    item.answers, item.replaces = answers, replaces
                    item.updated_turn = self.turn
                    self._event("navazano", item, f"answers={answers}, replaces={replaces}")
                    return item
            # Stejná slova pro jiný bod nejsou stejný souhlas; původní vazbu nepřepisujeme.
        return self._new(text, kind, Status.PROPOSED, Origin.MODEL, answers=answers, replaces=replaces)

    def add_open(self, text: str, kind: Kind = Kind.OTHER, *, focus: Focus | None = None,
                 depends_on: list[str] | None = None) -> Item:
        parents = []
        for key in depends_on or ():
            parent = self.get(key)
            if parent.status not in (Status.OPEN, Status.CONFIRMED):
                raise InvalidTransition(f"Předpoklad {key} není otevřený ani potvrzený.")
            parents.append(parent.answers or parent.id)
        existing = self.find_by_text(text, *ACTIVE)
        if existing is not None:
            if parents and set(parents) != set(existing.depends_on):
                raise InvalidTransition(f"Nelze přepsat předpoklady existujícího bodu {existing.id}.")
            return existing
        item = self._new(text, kind, Status.OPEN, Origin.MODEL)
        item.focus = focus
        item.depends_on = list(dict.fromkeys(parents))
        return item

    def skip(self, item_id: str) -> Item:
        item = self._open(item_id)
        item.skipped = True
        self._event("preskoceno", item)
        return item

    def mark_dont_know(self, item_id: str) -> Item:
        item = self._open(item_id)
        item.dont_know = True
        self._event("nevim", item)
        return item

    def _open(self, item_id: str) -> Item:
        item = self.get(item_id)
        if item.status is not Status.OPEN:
            raise InvalidTransition(f"Bod {item_id} není otevřený.")
        return item

    # --- řízení rozhovoru -------------------------------------------------

    def request_stop(self) -> None:
        self.stop_requested = True
        self._event("stop")

    def set_depth(self, depth: Depth) -> None:
        self.depth = depth
        self._event("hloubka", detail=depth.value)

    def register_progress(self) -> None:
        """Uzavře pozorování tahu: pokrok je jen změna, která přišla od uživatele."""
        self.stalled_turns = 0 if self.progress_this_turn else self.stalled_turns + 1
        self.turns_since_summary += 1
        self.progress_this_turn = False
