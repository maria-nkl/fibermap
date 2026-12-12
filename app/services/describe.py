"""Человекочитаемое описание изменений черновика (для проверки и журнала)."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import VERSIONED_MODELS, Cable, ChangeSet, Cross, Muff, Node, Ownership, Pole, Port, Segment, Splice
from app.services.drafts import lock_key
from app.services.view import NetView

FIELD = {
    "lat": "широта", "lon": "долгота", "name": "наименование", "address": "адрес", "location": "местоположение",
    "status": "статус", "owner_id": "владелец", "mark_id": "марка", "lay_id": "тип прокладки", "geom": "геометрия",
    "pole_uids": "опоры на участке", "connector_id": "тип разъёма", "seg_uid": "подключённое волокно",
    "fiber": "номер волокна", "n": "порядковый номер", "a_uid": "начало", "b_uid": "конец",
    "pole_uid": "опора", "muff_type_id": "тип муфты", "cross_type_id": "тип кросса", "date_to": "дата окончания",
    "reserve_m": "запас, м", "fact_len_m": "фактическая длина, м", "note": "примечание", "marking": "маркировка",
    "pole_type_id": "тип опоры", "kind": "вид", "access": "доступ", "reserves": "запасы", "year": "год",
    "number": "обозначение", "room": "помещение", "internal_lengths": "длина внутри здания",
    "f_from": "первое волокно", "f_to": "последнее волокно", "date_from": "дата начала",
    "project_no": "проектный номер", "basis": "основание", "org_id": "организация",
}
_SKIP = {"id", "uid", "draft_id", "version"}


def label(v: NetView, obj) -> str:
    if isinstance(obj, (Pole, Node, Cross, Muff, Cable)):
        kind = {Pole: "Опора", Node: "Узел", Cross: "Кросс", Muff: "Муфта", Cable: "Линия"}[type(obj)]
        return f"{kind} {obj.number}"
    if isinstance(obj, Segment):
        c = v.cables.get(obj.cable_uid)
        return f"{c.number if c else '?'} участок {obj.n}"
    if isinstance(obj, Port):
        c = v.crosses.get(obj.cross_uid)
        return f"{c.number if c else '?'} порт {obj.n}"
    if isinstance(obj, Splice):
        return (f"Сварка в {v.place_number(obj.place_uid)}: {v.seg_name(obj.a_seg)} вол. {obj.a_fiber} ⟷ "
                f"{v.seg_name(obj.b_seg)} вол. {obj.b_fiber}")
    if isinstance(obj, Ownership):
        return f"Владение вол. {obj.f_from}–{obj.f_to} ({v.orgs[obj.org_id].name})"
    return type(obj).__name__


def _val(v: NetView, key: str, val) -> str:
    if val is None:
        return "—"
    if key == "owner_id" or key == "org_id":
        return v.orgs[val].name if val in v.orgs else str(val)
    if key in ("mark_id",):
        return v.marks[val].name if val in v.marks else str(val)
    refs = {"muff_type_id": v.muff_types, "cross_type_id": v.cross_types, "connector_id": v.connectors}
    if key in refs and val in refs[key]:
        return refs[key][val].name if key != "connector_id" else refs[key][val].label
    if key == "lay_id":
        return v.lays[val].name if val in v.lays else str(val)
    if key == "seg_uid":
        return v.seg_name(val)
    if key in ("a_uid", "b_uid", "pole_uid"):
        return v.place_number(val) if val in v.muffs or val in v.crosses else (v.poles[val].number if val in v.poles else val)
    if key == "status":
        from app.models import CABLE_STATUSES
        return CABLE_STATUSES.get(val, val)
    if isinstance(val, float):
        return f"{val:.6f}".rstrip("0").rstrip(".")
    return str(val)


def diff_entries(s: Session, draft: ChangeSet) -> list[tuple[str, str]]:
    """[(uid корневого объекта для журнала, текст)] по всем изменённым записям черновика."""
    dv = NetView(s, draft.id)
    pv = NetView(s, None)
    out: list[tuple[str, str]] = []
    for m in VERSIONED_MODELS:
        for d in s.scalars(select(m).where(m.draft_id == draft.id)):
            prod = s.scalar(select(m).where(m.uid == d.uid, m.draft_id.is_(None)))
            root = lock_key(d)
            if prod is None:
                if not d.is_deleted:
                    out.append((root, f"Добавлено: {label(dv, d)}"))
                continue
            if d.is_deleted and not prod.is_deleted:
                out.append((root, f"Удалено: {label(pv, prod)}"))
                continue
            changes = []
            for c in d.__table__.columns:
                if c.key in _SKIP:
                    continue
                a, b = getattr(prod, c.key), getattr(d, c.key)
                if a != b:
                    if c.key == "span_lays":
                        changes.append("прокладка по пролётам: " + dv.lay_label(d, with_len=True))
                    elif c.key == "geom":
                        changes.append(f"трасса: {len(a)} → {len(b)} точек, "
                                       f"{round(pv.seg_length(prod))} → {round(dv.seg_length(d))} м")
                    elif c.key in ("reserves", "internal_lengths"):
                        for uid in sorted(set(a or {}) | set(b or {})):
                            old, new = (a or {}).get(uid), (b or {}).get(uid)
                            if old != new:
                                changes.append(f"{FIELD[c.key]}, {dv.seg_name(uid)}: "
                                               f"{_val(pv, c.key, old)} → {_val(dv, c.key, new)} м")
                    elif c.key == "pole_uids":
                        changes.append("опоры: " + ", ".join(dv.poles[u].number for u in b if u in dv.poles))
                    else:
                        changes.append(f"{FIELD.get(c.key, c.key)}: {_val(pv, c.key, a)} → {_val(dv, c.key, b)}")
            if changes:
                out.append((root, f"Изменено: {label(dv, d)} — " + " · ".join(changes)))
    return out


def review_groups(s: Session, draft: ChangeSet) -> list[dict]:
    v, previous = NetView(s, draft.id), NetView(s)
    groups = {}
    kinds = ("cable", "node", "cross", "muff", "pole")
    for uid, entry in diff_entries(s, draft):
        group = groups.get(uid)
        if group is None:
            for kind in kinds:
                key = kind + ("es" if kind == "cross" else "s")
                obj = getattr(v, key).get(uid) or getattr(previous, key).get(uid)
                if obj:
                    name = label(v, obj)
                    if kind == "cable":
                        snapshot = v if uid in v.cables else previous
                        name += f" · {snapshot.cable_label(uid)}"
                    group = {"uid": uid, "name": name, "kind": kind, "entries": []}
                    break
            else:
                group = {"uid": uid, "name": "Связанные изменения", "kind": "", "entries": []}
            groups[uid] = group
        group["entries"].append(entry)
    return sorted(groups.values(), key=lambda group: (group["kind"] != "cable", group["name"]))
