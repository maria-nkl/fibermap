"""JSON API: GeoJSON для карты и QGIS, поиск, справочники, операции редактирования в черновике."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import can_edit_draft, check_csrf, current_draft, current_user, require_editor
from app.db import get_session
from app.models import AuditLog, ChangeSet, Cross, Lock, Muff, Node, Port, Splice, User
from app.services import drafts, geometry, network
from app.services.drafts import DraftError
from app.services.view import NetView

router = APIRouter(prefix="/api", dependencies=[Depends(check_csrf)])


def _draft(request: Request, s: Session, user: User) -> ChangeSet:
    d = current_draft(request, s, user)
    if d is None:
        raise DraftError("Сначала начните или откройте черновик")
    if not can_edit_draft(user, d):
        raise HTTPException(403, "Черновик на проверке")
    if d.status == "review":
        s.info["review_draft_id"] = d.id
        s.info["review_author"] = user.id
    return d


def _done(s: Session, **extra) -> dict:
    did = s.info.get("review_draft_id")
    if did:
        s.add(AuditLog(user_id=s.info["review_author"], draft_number=s.get(ChangeSet, did).number,
                       object_uid="draft", text="Администратор внёс правки при проверке черновика"))
    s.commit()
    return {"ok": True, **extra}


# --------------------------------------------------------------------------- чтение
@router.get("/geo")
def geo(request: Request, all: bool = False, s: Session = Depends(get_session), user: User = Depends(current_user)):
    """Вся сеть в GeoJSON (WGS84). В режиме черновика — версия черновика.
    ?all=1 — для выгрузки в QGIS: действующая версия, включая выведенные из эксплуатации линии."""
    d = None if all else current_draft(request, s, user)
    v = NetView(s, d.id if d else None)
    locks = {lk.object_uid: lk.draft_id for lk in s.scalars(select(Lock))}
    numbers = {c.id: c.number for c in s.scalars(select(ChangeSet).where(ChangeSet.id.in_(set(locks.values()))))}
    did = d.id if d else None

    def lock(uid: str) -> str | None:
        x = locks.get(uid)
        return numbers.get(x) if x and x != did else None

    touched_places = set()
    touched_segments = set()
    touched_buildings = set()
    if d:
        prior_ports = drafts.resolve(s, Port)
        for obj in drafts.changed_rows(s, d):
            if isinstance(obj, (Cross, Muff)):
                touched_places.add(obj.uid)
            elif isinstance(obj, Node):
                touched_buildings.add(obj.uid)
            elif isinstance(obj, Port):
                old = prior_ports.get(obj.uid)
                touched_segments.add(obj.seg_uid)
                if old:
                    touched_segments.add(old.seg_uid)
            elif isinstance(obj, Splice):
                touched_segments.update((obj.a_seg, obj.b_seg))
    touched_places.update(c.uid for c in v.crosses.values() if c.node_uid in touched_buildings)
    touched_cables = {sg.cable_uid for sg in v.segments.values()
                      if sg.uid in touched_segments or sg.a_uid in touched_places or sg.b_uid in touched_places}
    touched_cables.update(key for key, lid in locks.items() if lid == did and key in v.cables)
    feats = []
    for sg in v.segments.values():
        c = v.cables.get(sg.cable_uid)
        if c is None or (c.status == "decommissioned" and not all and c.draft_id is None):
            continue
        lay = v.lays[sg.lay_id]
        runs = [{"i0": i0, "i1": i1, "lay_id": lid, "lay": v.lays[lid].code, "lay_name": v.lays[lid].name,
                 "color": v.lays[lid].color, "weight": v.lays[lid].weight, "dash": v.lays[lid].dash}
                for i0, i1, lid in v.span_runs(sg)]
        feats.append({"type": "Feature", "geometry": {"type": "LineString", "coordinates": sg.geom}, "properties": {
            "kind": "segment", "uid": sg.uid, "cable_uid": c.uid, "number": c.number, "n": sg.n,
            "segments": len(v.segs_by_cable[c.uid]), "a": v.place_number(sg.a_uid), "b": v.place_number(sg.b_uid),
            "mark": v.seg_mark(sg).name, "capacity": v.seg_capacity(sg), "owner": v.orgs[c.owner_id].name,
            "lay": lay.code, "lay_name": lay.name, "color": lay.color, "weight": lay.weight, "dash": lay.dash,
            "runs": runs, "spans": v.spans(sg), "lay_text": v.lay_label(sg, with_len=True),
            "length_m": round(geometry.length_m(sg.geom)), "reserve_m": sg.reserve_m, "status": c.status,
            "draft": sg.draft_id is not None or c.draft_id is not None or c.uid in touched_cables,
            "unfinished": [i for i, uid in ((0, sg.a_uid), (-1, sg.b_uid)) if not uid], "locked": lock(c.uid), "version": sg.version,
            "ownership": [f"{o.f_from}–{o.f_to} — {v.orgs[o.org_id].name}" for o in v.own_by_cable.get(c.uid, [])
                          if o.active],
        }})
    muff_poles = {m.pole_uid for m in v.muffs.values()}
    for p in v.poles.values():
        lines = sorted({v.cables[sg.cable_uid].number for sg in v.segments.values()
                        if p.uid in (sg.pole_uids or []) and sg.cable_uid in v.cables})
        feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [p.lon, p.lat]}, "properties": {
            "kind": "pole", "uid": p.uid, "number": p.number, "type": v.pole_types[p.pole_type_id].name
            if p.pole_type_id in v.pole_types else "", "owner": v.orgs[p.owner_id].name if p.owner_id else "",
            "lines": lines, "has_muff": p.uid in muff_poles, "draft": p.draft_id is not None, "locked": lock(p.uid),
            "version": p.version}})
    for m in v.muffs.values():
        feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [m.lon, m.lat]}, "properties": {
            "kind": "muff", "uid": m.uid, "number": m.number, "type": v.muff_types[m.muff_type_id].name,
            "draft": m.draft_id is not None or m.uid in touched_places, "locked": lock(m.uid)}})
    for n in v.nodes.values():
        cr = [c for c in v.crosses.values() if c.node_uid == n.uid]
        feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [n.lon, n.lat]}, "properties": {
            "kind": "node", "uid": n.uid, "number": n.number, "name": n.name or "", "address": n.address or "",
            "crosses": [{"uid": c.uid, "number": c.number, "capacity": v.cross_capacity(c.uid),
                         "used": v.fibers_at_cross(c.uid),
                         "location": ", ".join(x for x in (c.room, c.location) if x)}
                        for c in sorted(cr, key=lambda c: c.number)],
            "draft": n.draft_id is not None or any(c.draft_id for c in cr),
            "locked": (lock(n.uid) or next((lock(c.uid) for c in cr if lock(c.uid)), None))}})
    return {"type": "FeatureCollection", "features": feats}


@router.get("/search")
def search(request: Request, q: str = "", s: Session = Depends(get_session), user: User = Depends(current_user)):
    q = q.strip().lower()
    if len(q) < 2:
        return []
    d = current_draft(request, s, user)
    v = NetView(s, d.id if d else None)
    out = []
    for c in v.crosses.values():
        n = v.nodes.get(c.node_uid)
        out.append({"number": c.number, "text": f"Кросс · {n.name or ''}, {c.room or ''} · {n.address or ''}",
                    "kind": "cross",
                    "uid": c.uid, "ll": [n.lat, n.lon]})
    for n in v.nodes.values():
        out.append({"number": n.number, "text": f"Здание · {n.name or ''}, {n.address or ''}", "kind": "node",
                    "uid": n.uid,
                    "ll": [n.lat, n.lon]})
    for m in v.muffs.values():
        out.append({"number": m.number, "text": "Муфта", "kind": "muff", "uid": m.uid, "ll": [m.lat, m.lon]})
    for c in v.cables.values():
        segs = v.segs_by_cable.get(c.uid) or []
        if segs:
            mid = segs[0].geom[len(segs[0].geom) // 2]
            out.append({"number": c.number, "text": f"Линия · {v.marks[c.mark_id].name} · {v.orgs[c.owner_id].name}",
                        "kind": "cable", "uid": c.uid, "ll": [mid[1], mid[0]]})
    for p in v.poles.values():
        out.append({"number": p.number, "text": "Опора", "kind": "pole", "uid": p.uid, "ll": [p.lat, p.lon]})
    return [o for o in out if q in (o["number"] + " " + o["text"]).lower()][:12]


@router.get("/refs")
def refs(s: Session = Depends(get_session), user: User = Depends(current_user)):
    v = NetView(s)
    alive = lambda d: [x for x in d.values() if not x.is_deleted]  # noqa: E731
    return {
        "marks": [{"id": m.id, "name": m.name, "capacity": m.capacity} for m in alive(v.marks)],
        "orgs": [{"id": o.id, "name": o.name} for o in alive(v.orgs)],
        "cable_owners": [{"id": o.id, "name": o.name} for o in alive(v.orgs) if o.owns_cables],
        "pole_owners": [{"id": o.id, "name": o.name} for o in alive(v.orgs) if o.owns_poles],
        "lays": [{"id": x.id, "code": x.code, "name": x.name} for x in alive(v.lays)],
        "muff_types": [{"id": x.id, "name": x.name} for x in alive(v.muff_types)],
        "cross_types": [{"id": x.id, "name": x.name, "capacity": x.capacity} for x in alive(v.cross_types)],
        "connectors": [{"id": x.id, "name": x.label} for x in alive(v.connectors)],
        "pole_types": [{"id": x.id, "name": x.name} for x in alive(v.pole_types)],
    }


# --------------------------------------------------------------------------- опоры
class PointIn(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class PoleIn(PointIn):
    pole_type_id: int | None = None
    owner_id: int | None = None
    marking: str | None = None


class MoveIn(PointIn):
    version: int | None = None
    confirmed: list[str] | None = None


@router.post("/poles")
def pole_create(body: PoleIn, request: Request, s: Session = Depends(get_session), u: User = Depends(require_editor)):
    p = network.create_pole(s, _draft(request, s, u), body.lat, body.lon, body.pole_type_id, body.owner_id,
                            body.marking)
    return _done(s, uid=p.uid, number=p.number)


@router.patch("/poles/{uid}")
def pole_move(uid: str, body: MoveIn, request: Request, s: Session = Depends(get_session),
              u: User = Depends(require_editor)):
    network.move_pole(s, _draft(request, s, u), uid, body.lat, body.lon, body.version, body.confirmed)
    return _done(s)


@router.post("/poles/{uid}/attach")
def pole_attach(uid: str, request: Request, s: Session = Depends(get_session), u: User = Depends(require_editor)):
    network.attach_pole(s, _draft(request, s, u), uid)
    return _done(s)


@router.delete("/poles/{uid}")
def pole_delete(uid: str, request: Request, s: Session = Depends(get_session), u: User = Depends(require_editor)):
    network.delete_pole(s, _draft(request, s, u), uid)
    return _done(s)


# --------------------------------------------------------------------------- узлы и кроссы
class NodeIn(PointIn):
    name: str | None = None
    address: str | None = None
    kind: str = "здание"
    cross_type_id: int | None = None  # первый кросс здания (необязательно)
    connector_id: int | None = None
    room: str | None = None
    location: str | None = None


@router.post("/nodes")
def node_create(body: NodeIn, request: Request, s: Session = Depends(get_session), u: User = Depends(require_editor)):
    d = _draft(request, s, u)
    n = network.create_node(s, d, body.lat, body.lon, body.name, body.address, body.kind)
    c = network.create_cross(s, d, n.uid, body.cross_type_id, body.connector_id, body.location, room=body.room) \
        if body.cross_type_id else None
    return _done(s, uid=n.uid, number=n.number, cross_uid=c.uid if c else None, cross_number=c.number if c else None)


class NodePatch(BaseModel):
    name: str | None = None
    address: str | None = None
    kind: str | None = None
    access: str | None = None
    version: int | None = None


@router.patch("/nodes/{uid}")
def node_patch(uid: str, body: NodePatch, request: Request, s: Session = Depends(get_session),
               u: User = Depends(require_editor)):
    network.update_node(s, _draft(request, s, u), uid, body.version,
                        **body.model_dump(exclude_unset=True, exclude={"version"}))
    return _done(s)


class CrossIn(BaseModel):
    cross_type_id: int
    connector_id: int | None = None
    room: str | None = None
    location: str | None = None
    name: str | None = None


@router.post("/nodes/{uid}/crosses")
def node_add_cross(uid: str, body: CrossIn, request: Request, s: Session = Depends(get_session),
                   u: User = Depends(require_editor)):
    """Ещё один кросс в существующем узле (здании)."""
    c = network.create_cross(s, _draft(request, s, u), uid, body.cross_type_id, body.connector_id, body.location,
                             body.name, body.room)
    return _done(s, uid=c.uid, number=c.number)


@router.delete("/crosses/{uid}")
def cross_delete(uid: str, request: Request, s: Session = Depends(get_session), u: User = Depends(require_editor)):
    network.delete_cross(s, _draft(request, s, u), uid)
    return _done(s)


@router.delete("/nodes/{uid}")
def node_delete(uid: str, request: Request, s: Session = Depends(get_session), u: User = Depends(require_editor)):
    network.delete_node(s, _draft(request, s, u), uid)
    return _done(s)


class CrossPatch(BaseModel):
    connector_id: int | None = None
    room: str | None = None
    location: str | None = None
    cross_type_id: int | None = None
    version: int | None = None


@router.patch("/crosses/{uid}")
def cross_patch(uid: str, body: CrossPatch, request: Request, s: Session = Depends(get_session),
                u: User = Depends(require_editor)):
    fields = body.model_dump(exclude_unset=True, exclude={"version"})
    network.update_cross(s, _draft(request, s, u), uid, body.version, **fields)
    return _done(s)


class PortIn(BaseModel):
    n: int | None = None  # без номера — наименьший свободный
    connector_id: int | None = None


@router.post("/crosses/{uid}/ports")
def port_add(uid: str, request: Request, body: PortIn | None = None, s: Session = Depends(get_session),
             u: User = Depends(require_editor)):
    body = body or PortIn()
    p = network.add_port(s, _draft(request, s, u), uid, body.n, body.connector_id)
    return _done(s, n=p.n)


@router.delete("/crosses/{uid}/ports/{n}")
def port_remove(uid: str, n: int, request: Request, s: Session = Depends(get_session),
                u: User = Depends(require_editor)):
    network.remove_port(s, _draft(request, s, u), uid, n)
    return _done(s)


class ConnectIn(BaseModel):
    end: str  # "seg_uid:fiber"


@router.post("/crosses/{uid}/ports/{n}/connect")
def port_connect(uid: str, n: int, body: ConnectIn, request: Request, s: Session = Depends(get_session),
                 u: User = Depends(require_editor)):
    seg, f = _end(body.end)
    network.connect_port(s, _draft(request, s, u), uid, n, seg, f)
    return _done(s)


@router.delete("/crosses/{uid}/ports/{n}/connect")
def port_disconnect(uid: str, n: int, request: Request, s: Session = Depends(get_session),
                    u: User = Depends(require_editor)):
    network.disconnect_port(s, _draft(request, s, u), uid, n)
    return _done(s)


class ConnectorIn(BaseModel):
    connector_id: int | None = None


@router.put("/crosses/{uid}/ports/{n}/connector")
def port_connector(uid: str, n: int, body: ConnectorIn, request: Request, s: Session = Depends(get_session),
                   u: User = Depends(require_editor)):
    network.set_port_connector(s, _draft(request, s, u), uid, n, body.connector_id)
    return _done(s)


# --------------------------------------------------------------------------- линии
class CableIn(BaseModel):
    coords: list[list[float]]
    mark_id: int
    owner_id: int
    lay_id: int
    name: str | None = None
    year: int | None = None
    a_uid: str | None = None  # кросс в начале, если в узле их несколько
    b_uid: str | None = None
    pole_type_id: int | None = None  # для воздушной линии: тип и владелец автоматически поставленных опор
    pole_owner_id: int | None = None


@router.post("/cables")
def cable_create(body: CableIn, request: Request, s: Session = Depends(get_session),
                 u: User = Depends(require_editor)):
    c = network.create_cable(s, _draft(request, s, u), body.coords, body.mark_id, body.owner_id, body.lay_id,
                             body.name, body.year, body.a_uid, body.b_uid, body.pole_type_id, body.pole_owner_id,
                             allow_unfinished=True)
    return _done(s, uid=c.uid, number=c.number, new_poles=c.new_poles, new_crosses=c.new_crosses,
                 new_entries=c.new_entries)


class SpanIn(BaseModel):
    index: int | None = None  # номер пролёта с 0; None — весь участок
    lay_id: int
    pole_type_id: int | None = None


@router.patch("/segments/{uid}/spans")
def segment_span(uid: str, body: SpanIn, request: Request, s: Session = Depends(get_session),
                 u: User = Depends(require_editor)):
    _, created = network.set_span_lay(s, _draft(request, s, u), uid, body.index, body.lay_id, body.pole_type_id)
    return _done(s, new_poles=created)


class SegmentPatch(BaseModel):
    moved_index: int | None = None
    confirmed: list[str] | None = None
    coords: list[list[float]] | None = None
    lay_id: int | None = None
    mark_id: int | None = None
    reserve_m: float | None = None
    fact_len_m: float | None = None
    depth_m: float | None = None
    height_m: float | None = None
    version: int | None = None


@router.patch("/segments/{uid}")
def segment_patch(uid: str, body: SegmentPatch, request: Request, s: Session = Depends(get_session),
                  u: User = Depends(require_editor)):
    d = _draft(request, s, u)
    if body.coords is not None:
        network.update_segment_geom(s, d, uid, body.coords, body.version, body.moved_index, body.confirmed)
    fields = body.model_dump(exclude_unset=True, exclude={"coords", "version", "moved_index", "confirmed"})
    if fields:
        network.update_segment(s, d, uid, **fields)
    return _done(s)


@router.post("/cables/{uid}/decommission")
def cable_decommission(uid: str, request: Request, s: Session = Depends(get_session),
                       u: User = Depends(require_editor)):
    network.decommission_cable(s, _draft(request, s, u), uid)
    return _done(s)


class OwnershipIn(BaseModel):
    f_from: int
    f_to: int
    org_id: int
    basis: str | None = None


@router.post("/cables/{uid}/ownership")
def cable_ownership(uid: str, body: OwnershipIn, request: Request, s: Session = Depends(get_session),
                    u: User = Depends(require_editor)):
    network.set_ownership(s, _draft(request, s, u), uid, body.f_from, body.f_to, body.org_id, body.basis)
    return _done(s)


class OwnershipPatch(OwnershipIn):
    date_from: date | None = None
    date_to: date | None = None


@router.patch("/ownership/{uid}")
def ownership_patch(uid: str, body: OwnershipPatch, request: Request, s: Session = Depends(get_session),
                    u: User = Depends(require_editor)):
    network.update_ownership(s, _draft(request, s, u), uid, **body.model_dump())
    return _done(s)


class EntryLengthIn(BaseModel):
    meters: float | None = Field(default=None, ge=0, allow_inf_nan=False)


@router.put("/places/{uid}/entries/{seg_uid}")
def entry_length(uid: str, seg_uid: str, body: EntryLengthIn, request: Request,
                 s: Session = Depends(get_session), u: User = Depends(require_editor)):
    network.set_entry_length(s, _draft(request, s, u), uid, seg_uid, body.meters)
    return _done(s)


# --------------------------------------------------------------------------- муфты и сварки
class MuffPatch(BaseModel):
    number: str | None = Field(default=None, max_length=12)
    muff_type_id: int | None = None
    version: int | None = None


@router.patch("/muffs/{uid}")
def muff_patch(uid: str, body: MuffPatch, request: Request, s: Session = Depends(get_session),
               u: User = Depends(require_editor)):
    network.update_muff(s, _draft(request, s, u), uid, body.version,
                        **body.model_dump(exclude_unset=True, exclude={"version"}))
    return _done(s)



class MuffIn(PointIn):
    muff_type_id: int


@router.post("/muffs")
def muff_place(body: MuffIn, request: Request, s: Session = Depends(get_session), u: User = Depends(require_editor)):
    m = network.place_muff(s, _draft(request, s, u), body.lat, body.lon, body.muff_type_id)
    return _done(s, uid=m.uid, number=m.number)


@router.delete("/muffs/{uid}")
def muff_delete(uid: str, request: Request, s: Session = Depends(get_session), u: User = Depends(require_editor)):
    network.delete_muff(s, _draft(request, s, u), uid)
    return _done(s)


def _end(key: str) -> tuple[str, int]:
    try:
        seg, f = key.split(":")
        return seg, int(f)
    except ValueError as e:
        raise HTTPException(422, "Неверный конец волокна") from e


class SpliceIn(BaseModel):
    muff_uid: str
    a: str
    b: str


@router.post("/splices")
def splice_add(body: SpliceIn, request: Request, s: Session = Depends(get_session), u: User = Depends(require_editor)):
    (sa, fa), (sb, fb) = _end(body.a), _end(body.b)
    sp = network.add_splice(s, _draft(request, s, u), body.muff_uid, sa, fa, sb, fb)
    return _done(s, uid=sp.uid)


@router.delete("/splices/{uid}")
def splice_delete(uid: str, request: Request, s: Session = Depends(get_session), u: User = Depends(require_editor)):
    network.delete_splice(s, _draft(request, s, u), uid)
    return _done(s)


__all__ = ["router", "drafts"]
