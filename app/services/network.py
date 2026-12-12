"""Операции над сетью. Все изменения выполняются в черновике (см. drafts.writable/create/remove)."""
from __future__ import annotations

from datetime import date
from math import isfinite

from sqlalchemy.orm import Session

from app import config
from app.models import Cable, ChangeSet, Cross, Muff, Node, Ownership, Pole, Port, Segment, Splice
from app.services import geometry
from app.services.drafts import DraftError, LockedError, NotFound, check_version, create, remove, writable
from app.services.view import NetView


def _view(s: Session, draft: ChangeSet) -> NetView:
    return NetView(s, draft.id)


def _need(d: dict, uid: str, what: str):
    if uid not in d:
        raise NotFound(f"{what} не найден(а)")
    return d[uid]


# --------------------------------------------------------------------------- опоры
def create_pole(s: Session, draft: ChangeSet, lat: float, lon: float, pole_type_id: int | None = None,
                owner_id: int | None = None, marking: str | None = None) -> Pole:
    if owner_id is not None:
        _check_owner(_view(s, draft), owner_id, "owns_poles")
    return create(s, draft, Pole, lat=lat, lon=lon, pole_type_id=pole_type_id, owner_id=owner_id, marking=marking)


def move_pole(s: Session, draft: ChangeSet, uid: str, lat: float, lon: float, version: int | None = None,
              confirmed: list[str] | None = None) -> Pole:
    """Перемещает опору, установленные на ней муфты и связанные участки."""
    v = _view(s, draft)
    p = _need(v.poles, uid, "Опора")
    check_version(p, version)
    objects = [p, *(m for m in v.muffs.values() if m.pole_uid == uid)]
    _move_linked(s, draft, v, objects, [lon, lat], None, set(confirmed or []))
    return _view(s, draft).poles[uid]


def delete_pole(s: Session, draft: ChangeSet, uid: str) -> None:
    v = _view(s, draft)
    p = _need(v.poles, uid, "Опора")
    for m in v.muffs.values():
        if m.pole_uid == uid:
            raise DraftError(f"Нельзя удалить {p.number}: на опоре муфта {m.number}")
    for sg in v.segments.values():
        if uid in (sg.pole_uids or []):
            w = writable(s, draft, sg)
            w.pole_uids = [u for u in w.pole_uids if u != uid]
    remove(s, draft, p)


def attach_pole(s: Session, draft: ChangeSet, pole_uid: str, seg_uid: str | None = None) -> Segment:
    """Опора на линии становится точкой излома; создаётся связь «участок — опора»."""
    v = _view(s, draft)
    p = _need(v.poles, pole_uid, "Опора")
    pt = [p.lon, p.lat]
    if seg_uid is None:
        seg_uid = _nearest_segment(v, pt, config.SNAP_SEGMENT_M)
    sg = _need(v.segments, seg_uid, "Участок")
    spans = v.spans(sg)
    w = writable(s, draft, sg)
    if not any(geometry.dist_m(c, pt) <= config.POLE_ON_LINE_M for c in w.geom):
        new_geom = geometry.insert_vertex(w.geom, pt)
        _set_spans(w, _remap_spans(w.geom, spans, new_geom))
        w.geom = new_geom
    w.pole_uids = _poles_on(v, w.geom, set(w.pole_uids or []) | {pole_uid})
    return w


# --------------------------------------------------------------------------- пролёты и тип прокладки
def _remap_spans(old_geom: list, old_spans: list[int], new_geom: list) -> list[int]:
    """Типы прокладки для новой геометрии: каждый новый пролёт берёт тип ближайшего старого пролёта."""
    out = []
    for a, b in zip(new_geom, new_geom[1:]):
        mid = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]
        best = min(range(len(old_spans)), key=lambda i: geometry.project(old_geom[i:i + 2], mid)[0])
        out.append(old_spans[best])
    return out


def _set_spans(w: Segment, spans: list[int]) -> None:
    from collections import Counter
    if len(set(spans)) == 1:
        w.lay_id, w.span_lays = spans[0], None
    else:
        w.lay_id, w.span_lays = Counter(spans).most_common(1)[0][0], list(spans)


def _air_vertices(v: NetView, spans: list[int]) -> set[int]:
    """Промежуточные вершины, примыкающие к воздушному пролёту — на них нужна опора."""
    air = {k for k, x in v.lays.items() if x.code == "air"}
    return {i for i in range(1, len(spans)) if spans[i - 1] in air or spans[i] in air}


def _poles_on(v: NetView, geom: list, candidates: set[str]) -> list[str]:
    """Опоры, стоящие в вершинах линии, по порядку следования."""
    found = []
    for uid in candidates:
        p = v.poles.get(uid)
        if p and any(geometry.dist_m(c, [p.lon, p.lat]) <= config.POLE_ON_LINE_M for c in geom):
            found.append((geometry.along_m(geom, [p.lon, p.lat]), uid))
    return [u for _, u in sorted(found)]


def _ensure_poles(s: Session, draft: ChangeSet, v: NetView, geom: list, pole_type_id: int | None,
                  owner_id: int | None, need: set[int] | None = None) -> tuple[list, int]:
    """Воздушные пролёты: на промежуточных вершинах (need — их индексы; None — все) должна стоять опора.
    Вершина рядом с существующей опорой переносится на неё, иначе создаётся новая опора."""
    if pole_type_id is None:
        pole_type_id = next((t.id for t in v.pole_types.values() if not t.is_deleted), None)
    out, created = [list(geom[0])], 0
    for idx, c in enumerate(geom[1:-1], start=1):
        if need is not None and idx not in need:
            out.append(list(c))
            continue
        near = min(v.poles.values(), key=lambda p: geometry.dist_m([p.lon, p.lat], c), default=None)
        if near is not None and geometry.dist_m([near.lon, near.lat], c) <= config.AUTO_POLE_SNAP_M:
            out.append([near.lon, near.lat])
        else:
            p = create(s, draft, Pole, lat=c[1], lon=c[0], pole_type_id=pole_type_id, owner_id=owner_id)
            v.poles[p.uid] = p
            out.append(list(c))
            created += 1
    out.append(list(geom[-1]))
    return out, created


def _auto_poles(v: NetView, geom: list) -> list[str]:
    near = {p.uid for p in v.poles.values()
            if any(geometry.dist_m(c, [p.lon, p.lat]) <= config.POLE_ON_LINE_M for c in geom)}
    return _poles_on(v, geom, near)


# --------------------------------------------------------------------------- узлы и кроссы
def create_node(s: Session, draft: ChangeSet, lat: float, lon: float, name: str | None, address: str | None,
                kind: str = "здание") -> Node:
    return create(s, draft, Node, lat=lat, lon=lon, name=name, address=address, kind=kind)


def update_node(s: Session, draft: ChangeSet, uid: str, version: int | None = None, **fields) -> Node:
    v = _view(s, draft)
    n = _need(v.nodes, uid, "Здание")
    check_version(n, version)
    w = writable(s, draft, n)
    for k in ("name", "address", "kind", "access"):
        if k in fields:
            setattr(w, k, fields[k])
    return w


def create_cross(s: Session, draft: ChangeSet, node_uid: str, cross_type_id: int, connector_id: int | None = None,
                 location: str | None = None, name: str | None = None, room: str | None = None) -> Cross:
    v = _view(s, draft)
    _need(v.nodes, node_uid, "Узел")
    if cross_type_id not in v.cross_types:
        raise DraftError("Неизвестный тип кросса")
    return create(s, draft, Cross, node_uid=node_uid, cross_type_id=cross_type_id, connector_id=connector_id,
                  location=location, name=name, room=room)


def update_cross(s: Session, draft: ChangeSet, uid: str, version: int | None = None, **fields) -> Cross:
    v = _view(s, draft)
    c = _need(v.crosses, uid, "Кросс")
    check_version(c, version)
    if fields.get("cross_type_id") is not None and fields["cross_type_id"] != c.cross_type_id:
        ct = v.cross_types.get(fields["cross_type_id"])
        if ct is None:
            raise DraftError("Неизвестный тип кросса")
        fibers = v.fibers_at_cross(uid)
        top = max((p.n for p in v.ports_by_cross.get(uid, [])), default=0)
        if ct.capacity < fibers:
            raise DraftError(f"Ёмкость {ct.capacity} меньше заведённых волокон ({fibers})")
        if ct.capacity < top:
            raise DraftError(f"Ёмкость {ct.capacity} меньше номера добавленного порта {top} — удалите лишние порты")
    if fields.get("connector_id") is not None:
        connector = v.connectors.get(fields["connector_id"])
        if not connector or connector.is_deleted:
            raise DraftError("Неизвестный тип разъёма")
    w = writable(s, draft, c)
    for k in ("location", "room", "name", "connector_id", "cross_type_id"):
        if k in fields and (k != "cross_type_id" or fields[k] is not None):
            setattr(w, k, fields[k])
    return w


def delete_cross(s: Session, draft: ChangeSet, uid: str) -> None:
    """Удаление кросса из здания: только если на него не заведён ни один кабель. Порты удаляются вместе с ним."""
    v = _view(s, draft)
    c = _need(v.crosses, uid, "Кросс")
    segs = v.segs_at(uid)
    if segs:
        lines = ", ".join(sorted({v.cables[sg.cable_uid].number for sg in segs}))
        raise DraftError(f"На кросс {c.number} заведены линии: {lines}. Сначала переведите их на другой кросс "
                         f"или выведите из эксплуатации")
    for p in v.ports_by_cross.get(uid, []):
        remove(s, draft, p)
    remove(s, draft, c)


def delete_node(s: Session, draft: ChangeSet, uid: str) -> None:
    """Удаление здания (узла): только без кроссов."""
    v = _view(s, draft)
    n = _need(v.nodes, uid, "Узел")
    if any(c.node_uid == uid for c in v.crosses.values()):
        raise DraftError(f"В узле {n.number} есть кроссы — сначала удалите их")
    remove(s, draft, n)


def add_port(s: Session, draft: ChangeSet, cross_uid: str, n: int | None = None,
             connector_id: int | None = None) -> Port:
    """Добавляет порт с номером n (в любом порядке); без n — наименьший свободный номер."""
    v = _view(s, draft)
    _need(v.crosses, cross_uid, "Кросс")
    used = {p.n for p in v.ports_by_cross.get(cross_uid, [])}
    cap = v.cross_capacity(cross_uid)
    if n is None:
        n = next((i for i in range(1, cap + 1) if i not in used), None)
        if n is None:
            raise DraftError(f"Все {cap} портов уже добавлены — ёмкость кросса исчерпана")
    if not 1 <= n <= cap:
        raise DraftError(f"Номер порта должен быть от 1 до {cap}")
    if n in used:
        raise DraftError(f"Порт {n} уже добавлен")
    return create(s, draft, Port, cross_uid=cross_uid, n=n, connector_id=connector_id)


def remove_port(s: Session, draft: ChangeSet, cross_uid: str, n: int) -> None:
    v = _view(s, draft)
    port = next((p for p in v.ports_by_cross.get(cross_uid, []) if p.n == n), None)
    if port is None:
        raise NotFound("Порт не найден")
    if port.seg_uid:
        raise DraftError(f"Порт {n} занят — сначала отключите волокно")
    remove(s, draft, port)


def set_port_connector(s: Session, draft: ChangeSet, cross_uid: str, n: int, connector_id: int | None) -> Port:
    v = _view(s, draft)
    port = next((p for p in v.ports_by_cross.get(cross_uid, []) if p.n == n), None)
    if port is None:
        raise NotFound("Порт не найден")
    w = writable(s, draft, port)
    w.connector_id = connector_id
    return w


def connect_port(s: Session, draft: ChangeSet, cross_uid: str, n: int, seg_uid: str, fiber: int) -> Port:
    v = _view(s, draft)
    port = next((p for p in v.ports_by_cross.get(cross_uid, []) if p.n == n), None)
    if port is None:
        raise NotFound("Порт не найден — сначала добавьте его")
    sg = _need(v.segments, seg_uid, "Участок")
    if cross_uid not in (sg.a_uid, sg.b_uid):
        raise DraftError("Этот участок не заведён на кросс")
    if not 1 <= fiber <= v.seg_capacity(sg):
        raise DraftError("Нет такого волокна")
    if port.seg_uid:
        raise DraftError(f"Порт {n} занят")
    if v.port_at(cross_uid, seg_uid, fiber):
        raise DraftError("Волокно уже подключено к другому порту")
    w = writable(s, draft, port)
    w.seg_uid, w.fiber = seg_uid, fiber
    return w


def disconnect_port(s: Session, draft: ChangeSet, cross_uid: str, n: int) -> Port:
    v = _view(s, draft)
    port = next((p for p in v.ports_by_cross.get(cross_uid, []) if p.n == n), None)
    if port is None or not port.seg_uid:
        raise DraftError("Порт свободен")
    w = writable(s, draft, port)
    w.seg_uid, w.fiber = None, None
    return w


# --------------------------------------------------------------------------- линии
def _pick_cross_type(v: NetView, need: int) -> int:
    """Наименьший тип кросса, в который помещается need волокон."""
    alive = [t for t in v.cross_types.values() if not t.is_deleted]
    fits = sorted((t for t in alive if t.capacity >= need), key=lambda t: t.capacity)
    if not alive:
        raise DraftError("В справочнике нет типов кроссов")
    return (fits[0] if fits else max(alive, key=lambda t: t.capacity)).id


def _endpoint(s: Session, draft: ChangeSet, v: NetView, pt: list[float], chosen: str | None, need: int,
              created: list[str]) -> str | None:
    """Конец линии: выбранный кросс/муфта, ближайшая муфта или узел. Кабель, заведённый в узел
    без явного выбора кросса, получает НОВЫЙ кросс подходящей ёмкости (тип можно сменить позже)."""
    radius = config.SNAP_PLACE_M
    if chosen:
        if chosen not in v.muffs and chosen not in v.crosses:
            raise NotFound("Кросс или муфта не найдены")
        if geometry.dist_m(v.place_xy(chosen), pt) > radius:
            raise DraftError("Выбранный кросс/муфта далеко от конца линии")
        return chosen
    muff = min(v.muffs.values(), key=lambda m: geometry.dist_m([m.lon, m.lat], pt), default=None)
    node = min(v.nodes.values(), key=lambda n: geometry.dist_m([n.lon, n.lat], pt), default=None)
    dm = geometry.dist_m([muff.lon, muff.lat], pt) if muff else 1e9
    dn = geometry.dist_m([node.lon, node.lat], pt) if node else 1e9
    if dm <= radius and dm <= dn:
        return muff.uid
    if dn <= radius:
        c = create(s, draft, Cross, node_uid=node.uid, cross_type_id=_pick_cross_type(v, need))
        v.crosses[c.uid] = c
        created.append(c.number)
        return c.uid
    return None


def _nearest_segment(v: NetView, pt: list[float], radius: float) -> str:
    best, best_uid = radius, None
    for sg in v.segments.values():
        if v.cables.get(sg.cable_uid) is None or v.cables[sg.cable_uid].status == "decommissioned":
            continue
        d = geometry.project(sg.geom, pt)[0]
        if d <= best:
            best, best_uid = d, sg.uid
    if best_uid is None:
        raise DraftError("Рядом нет линии — поставьте муфту на линию")
    return best_uid


def _check_cross_capacity(v: NetView, cross_uid: str, extra: int) -> None:
    cap, used = v.cross_capacity(cross_uid), v.fibers_at_cross(cross_uid)
    if used + extra > cap:
        raise DraftError(f"Ёмкость кросса {v.crosses[cross_uid].number} ({cap}) меньше суммарной ёмкости "
                         f"заведённых кабелей ({used} + {extra})")


def create_cable(s: Session, draft: ChangeSet, coords: list[list[float]], mark_id: int, owner_id: int, lay_id: int,
                 name: str | None = None, year: int | None = None, a_uid: str | None = None,
                 b_uid: str | None = None, pole_type_id: int | None = None, pole_owner_id: int | None = None,
                 auto_poles: bool = True, allow_unfinished: bool = False) -> Cable:
    """Линия рисуется от муфты/кросса до муфты/кросса; концы привязываются к ним.
    Конец в здании без выбранного кросса получает новый кросс (cable.new_crosses — номера).
    Для воздушной прокладки на промежуточных вершинах автоматически ставятся опоры (cable.new_poles — сколько)."""
    v = _view(s, draft)
    _check_geometry(coords)
    if mark_id not in v.marks or lay_id not in v.lays or owner_id not in v.orgs:
        raise DraftError("Не заполнены марка, владелец или тип прокладки")
    _check_owner(v, owner_id, "owns_cables")
    if pole_owner_id is not None and v.lays[lay_id].code == "air":
        _check_owner(v, pole_owner_id, "owns_poles")
    cap = v.marks[mark_id].capacity
    new_crosses: list[str] = []
    a = _endpoint(s, draft, v, coords[0], a_uid, cap, new_crosses)
    b = _endpoint(s, draft, v, coords[-1], b_uid, cap, new_crosses)
    if not allow_unfinished and (not a or not b):
        raise DraftError("Начало и конец линии должны быть на муфте или в здании (кроссе)")
    if a and a == b:
        raise DraftError("Начало и конец линии совпадают")
    new_entries: list[str] = []
    for p in (a, b):
        if p in v.crosses:
            if not allow_unfinished:
                _check_cross_capacity(v, p, cap)
        elif p in v.muffs:
            m = v.muffs[p]
            used = len(v.segs_at(p))
            if used + 1 > v.muff_entries(m):
                # свободных вводов нет — добавляем ввод в муфту
                writable(s, draft, m).entries = used + 1
                new_entries.append(m.number)
    geom = [list(c) for c in coords]
    for index, end in ((0, a), (-1, b)):
        if end:
            geom[index] = v.place_xy(end)
    _check_geometry(geom)
    new_poles = 0
    if auto_poles and v.lays[lay_id].code == "air":
        geom, new_poles = _ensure_poles(s, draft, v, geom, pole_type_id, pole_owner_id)
    cable = create(s, draft, Cable, mark_id=mark_id, owner_id=owner_id, status="draft", name=name, year=year)
    create(s, draft, Segment, cable_uid=cable.uid, n=1, a_uid=a or "", b_uid=b or "", geom=geom, lay_id=lay_id,
           pole_uids=_auto_poles(v, geom))
    cable.new_poles = new_poles
    cable.new_crosses = new_crosses
    cable.new_entries = new_entries
    return cable


def _check_owner(v: NetView, owner_id: int, role: str) -> None:
    org = v.orgs.get(owner_id)
    if not org or org.is_deleted or not getattr(org, role):
        raise DraftError("Выберите организацию из соответствующего списка собственников")


def _check_geometry(coords: list[list[float]]) -> None:
    if len(coords) < 2:
        raise DraftError("Линия должна содержать хотя бы две точки")
    if any(len(p) != 2 or not all(isfinite(x) for x in p) or abs(p[0]) > 180 or abs(p[1]) > 90 for p in coords):
        raise DraftError("Некорректные координаты линии")
    if any(a == b for a, b in zip(coords, coords[1:])):
        raise DraftError("У линии есть пролёт нулевой длины")


def _vertex_objects(v: NetView, sg: Segment, index: int) -> list:
    point = sg.geom[index]
    endpoint = sg.a_uid if index == 0 else sg.b_uid if index == len(sg.geom) - 1 else None
    poles = {uid for uid in sg.pole_uids or [] if uid in v.poles
             and geometry.dist_m(point, [v.poles[uid].lon, v.poles[uid].lat]) <= config.POLE_ON_LINE_M}
    muff = v.muffs.get(endpoint)
    if muff and muff.pole_uid in v.poles:
        poles.add(muff.pole_uid)
    objects = [v.poles[uid] for uid in sorted(poles)]
    objects.extend(m for m in v.muffs.values() if m.uid == endpoint or m.pole_uid in poles)
    if endpoint in v.crosses:
        objects.append(v.nodes[v.crosses[endpoint].node_uid])
    return objects


def _move_linked(s: Session, draft: ChangeSet, v: NetView, objects: list, dest: list[float],
                 source: Segment | None, confirmed: set[str]) -> None:
    places = {obj.uid for obj in objects if isinstance(obj, Muff)}
    buildings = {obj.uid for obj in objects if isinstance(obj, Node)}
    places.update(c.uid for c in v.crosses.values() if c.node_uid in buildings)
    poles = {obj.uid: obj for obj in objects if isinstance(obj, Pole)}
    updated = {}
    for seg in v.segments.values():
        indices = {i for i, point in enumerate(seg.geom)
                   if any(uid in (seg.pole_uids or []) and
                          geometry.dist_m(point, [p.lon, p.lat]) <= config.POLE_ON_LINE_M
                          for uid, p in poles.items())}
        if seg.a_uid in places:
            indices.add(0)
        if seg.b_uid in places:
            indices.add(len(seg.geom) - 1)
        if indices:
            updated[seg.uid] = (seg, [list(dest) if i in indices else p for i, p in enumerate(seg.geom)])
    for seg, geom in updated.values():
        try:
            _check_geometry(geom)
        except DraftError as error:
            raise DraftError(f"Перенос невозможен на участке {v.seg_name(seg.uid)}. {error}") from error
    affected = {sg.cable_uid for sg, _ in updated.values()}
    if source:
        affected.discard(source.cable_uid)
    if affected - confirmed:
        labels = [v.cables[uid].number for uid in sorted(affected)]
        error = LockedError("Перенос затронет линии: " + ", ".join(sorted(labels)))
        error.affected = sorted(affected)
        raise error
    for seg, geom in updated.values():
        if source is None or seg.uid != source.uid:
            writable(s, draft, seg).geom = geom
    for obj in objects:
        w = writable(s, draft, obj)
        w.lon, w.lat = dest


def update_segment_geom(s: Session, draft: ChangeSet, seg_uid: str, coords: list[list[float]],
                        version: int | None = None, moved_index: int | None = None,
                        confirmed: list[str] | None = None) -> Segment:
    v = _view(s, draft)
    sg = _need(v.segments, seg_uid, "Участок")
    check_version(sg, version)
    _check_geometry(coords)
    geom = [list(c) for c in coords]
    if moved_index is not None:
        if (len(geom) != len(sg.geom) or not 0 <= moved_index < len(geom)
                or any(a != b for i, (a, b) in enumerate(zip(geom, sg.geom)) if i != moved_index)):
            raise DraftError("Геометрия участка изменилась. Обновите карту")
        if geom[moved_index] != sg.geom[moved_index]:
            objects = _vertex_objects(v, sg, moved_index)
            if objects:
                _move_linked(s, draft, v, objects, geom[moved_index], sg, set(confirmed or []))
                v = _view(s, draft)
    w = writable(s, draft, sg)
    for index, attr in ((0, "a_uid"), (-1, "b_uid")):
        end = getattr(sg, attr)
        if not end:
            end = _endpoint(s, draft, v, geom[index], None, v.seg_capacity(sg), [])
            if end and end != getattr(w, "b_uid" if attr == "a_uid" else "a_uid"):
                setattr(w, attr, end)
                if end in v.muffs and len(v.segs_at(end)) >= v.muff_entries(v.muffs[end]):
                    writable(s, draft, v.muffs[end]).entries = len(v.segs_at(end)) + 1
        if getattr(w, attr):
            geom[index] = v.place_xy(getattr(w, attr))
    _check_geometry(geom)
    spans = v.spans(sg) if moved_index is not None else _remap_spans(sg.geom, v.spans(sg), geom)
    owner = next((v.poles[u].owner_id for u in sg.pole_uids or [] if u in v.poles), None)
    geom, _ = _ensure_poles(s, draft, v, geom, None, owner, _air_vertices(v, spans))
    _check_geometry(geom)
    w.geom = geom
    _set_spans(w, spans)
    w.pole_uids = _poles_on(v, geom, set(sg.pole_uids or []) | set(_auto_poles(v, geom)))
    return w


def set_span_lay(s: Session, draft: ChangeSet, seg_uid: str, index: int | None, lay_id: int,
                 pole_type_id: int | None = None) -> tuple[Segment, int]:
    """Тип прокладки пролёта index (None — всего участка). Кабель может идти по земле, затем по опорам
    без муфты. На концах воздушных пролётов автоматически ставятся опоры. Возвращает (участок, новых опор)."""
    v = _view(s, draft)
    sg = _need(v.segments, seg_uid, "Участок")
    if lay_id not in v.lays:
        raise DraftError("Неизвестный тип прокладки")
    spans = v.spans(sg)
    if index is None:
        spans = [lay_id] * len(spans)
    elif 0 <= index < len(spans):
        spans[index] = lay_id
    else:
        raise DraftError("Нет такого пролёта")
    owner = next((v.poles[u].owner_id for u in sg.pole_uids or [] if u in v.poles), None)
    geom, created = _ensure_poles(s, draft, v, sg.geom, pole_type_id, owner, _air_vertices(v, spans))
    w = writable(s, draft, sg)
    w.geom = geom
    _set_spans(w, spans)
    w.pole_uids = _poles_on(v, geom, set(sg.pole_uids or []) | set(_auto_poles(v, geom)))
    return w, created


def update_segment(s: Session, draft: ChangeSet, seg_uid: str, **fields) -> Segment:
    v = _view(s, draft)
    sg = _need(v.segments, seg_uid, "Участок")
    if fields.get("lay_id") is not None:
        set_span_lay(s, draft, seg_uid, None, fields["lay_id"])
        v = _view(s, draft)
        sg = v.segments[seg_uid]
    w = writable(s, draft, sg)
    for k in ("reserve_m", "fact_len_m", "depth_m", "height_m"):
        if k in fields:
            setattr(w, k, fields[k])
    if "mark_id" in fields:
        mark_id = fields["mark_id"]
        mark = v.marks.get(mark_id or v.cables[sg.cable_uid].mark_id)
        if not mark or (mark_id and mark.is_deleted):
            raise DraftError("Неизвестная марка кабеля")
        port_fibers = [p.fiber for uid in (sg.a_uid, sg.b_uid)
                       for p in v.ports_by_cross.get(uid, []) if p.seg_uid == sg.uid]
        splice_fibers = [fiber for uid in (sg.a_uid, sg.b_uid) for sp in v.splices_by_place.get(uid, [])
                         for seg, fiber in ((sp.a_seg, sp.a_fiber), (sp.b_seg, sp.b_fiber)) if seg == sg.uid]
        if max(port_fibers + splice_fibers, default=0) > mark.capacity:
            raise DraftError("Новая марка не вмещает подключённые волокна. Сначала измените разварку")
        if any((o.date_to is None or o.date_to > date.today()) and o.f_to > mark.capacity
               for o in v.own_by_cable.get(sg.cable_uid, [])):
            raise DraftError("Новая марка не вмещает диапазон переданных волокон")
        for uid in (sg.a_uid, sg.b_uid):
            if uid in v.crosses:
                _check_cross_capacity(v, uid, mark.capacity - v.seg_capacity(sg))
        w.mark_id = mark_id
    return w


def decommission_cable(s: Session, draft: ChangeSet, cable_uid: str) -> Cable:
    v = _view(s, draft)
    c = _need(v.cables, cable_uid, "Линия")
    w = writable(s, draft, c)
    w.status = "decommissioned"
    return w


def set_ownership(s: Session, draft: ChangeSet, cable_uid: str, f_from: int, f_to: int, org_id: int,
                  basis: str | None = None) -> Ownership:
    """Передача диапазона волокон: пересекающиеся активные записи закрываются датой."""
    v = _view(s, draft)
    c = _need(v.cables, cable_uid, "Линия")
    cap = min((v.seg_capacity(sg) for sg in v.segs_by_cable[cable_uid]), default=v.marks[c.mark_id].capacity)
    org = v.orgs.get(org_id)
    if not org or org.is_deleted:
        raise DraftError("Неизвестная организация")
    if not 1 <= f_from <= f_to <= cap:
        raise DraftError(f"Диапазон должен быть в пределах 1–{cap}")
    today = date.today()
    for o in v.own_by_cable.get(cable_uid, []):
        if o.f_to < f_from or o.f_from > f_to:
            continue
        if o.date_from and o.date_from > today and (o.date_to is None or o.date_to > o.date_from):
            raise DraftError("Диапазон пересекается с запланированной арендой")
        if o.active:
            previous_end = o.date_to
            w = writable(s, draft, o)
            w.date_to = today
            # остатки старого диапазона вне нового сохраняются за прежним владельцем
            if o.f_from < f_from:
                create(s, draft, Ownership, cable_uid=cable_uid, f_from=o.f_from, f_to=f_from - 1, org_id=o.org_id,
                       date_from=today, date_to=previous_end, basis=o.basis)
            if o.f_to > f_to:
                create(s, draft, Ownership, cable_uid=cable_uid, f_from=f_to + 1, f_to=o.f_to, org_id=o.org_id,
                       date_from=today, date_to=previous_end, basis=o.basis)
    return create(s, draft, Ownership, cable_uid=cable_uid, f_from=f_from, f_to=f_to, org_id=org_id,
                  date_from=today, basis=basis)


def update_ownership(s: Session, draft: ChangeSet, uid: str, org_id: int, f_from: int, f_to: int,
                     basis: str | None, date_from: date | None, date_to: date | None) -> Ownership:
    v = _view(s, draft)
    record = next((o for rows in v.own_by_cable.values() for o in rows if o.uid == uid), None)
    if record is None:
        raise NotFound("Запись аренды не найдена")
    cap = min(v.seg_capacity(sg) for sg in v.segs_by_cable[record.cable_uid])
    if not 1 <= f_from <= f_to <= cap:
        raise DraftError(f"Диапазон должен быть в пределах 1–{cap}")
    if org_id not in v.orgs or v.orgs[org_id].is_deleted:
        raise DraftError("Неизвестная организация")
    if date_to and date_from and date_to < date_from:
        raise DraftError("Дата окончания раньше даты начала")
    if any(o.uid != uid and o.f_from <= f_to and o.f_to >= f_from
           and max(date_from or date.min, o.date_from or date.min) < min(date_to or date.max, o.date_to or date.max)
           for o in v.own_by_cable[record.cable_uid]):
        raise DraftError("Номера волокон и даты пересекаются с другой записью аренды")
    w = writable(s, draft, record)
    w.org_id, w.f_from, w.f_to, w.basis = org_id, f_from, f_to, basis
    w.date_from, w.date_to = date_from, date_to
    return w


def set_entry_length(s: Session, draft: ChangeSet, uid: str, seg_uid: str, meters: float | None) -> None:
    v = _view(s, draft)
    if seg_uid not in {sg.uid for sg in v.segs_at(uid)}:
        raise DraftError("Участок не заведён в этот объект")
    obj = _need(v.muffs | v.crosses, uid, "Муфта или кросс")
    field = "reserves" if isinstance(obj, Muff) else "internal_lengths"
    values = dict(getattr(obj, field) or {})
    if meters is None:
        values.pop(seg_uid, None)
    else:
        values[seg_uid] = meters
    setattr(writable(s, draft, obj), field, values)


# --------------------------------------------------------------------------- муфты
def update_muff(s: Session, draft: ChangeSet, uid: str, version: int | None, **fields) -> Muff:
    v = _view(s, draft)
    m = _need(v.muffs, uid, "Муфта")
    check_version(m, version)
    w = writable(s, draft, m)
    if "number" in fields:
        number = (fields["number"] or "").strip()
        if not number or any(x.uid != uid and x.number.casefold() == number.casefold() for x in v.muffs.values()):
            raise DraftError("Укажите уникальное обозначение муфты")
        w.number = number
    if fields.get("muff_type_id") is not None:
        mt = v.muff_types.get(fields["muff_type_id"])
        if not mt or mt.is_deleted:
            raise DraftError("Неизвестный тип муфты")
        if len(v.splices_by_place.get(uid, [])) > mt.max_splices:
            raise DraftError("Тип муфты не вмещает существующие сварки")
        w.muff_type_id = mt.id
        used = len(v.segs_at(uid))
        w.entries = used if used > mt.entries else None
    return w


def place_muff(s: Session, draft: ChangeSet, lat: float, lon: float, muff_type_id: int,
               seg_uid: str | None = None, mounted_on: date | None = None) -> Muff:
    """Установка муфты в пролёт: участок делится на два, создаются прямые сварки 1→1 … N→N."""
    v = _view(s, draft)
    if muff_type_id not in v.muff_types:
        raise DraftError("Неизвестный тип муфты")
    pt = [lon, lat]
    seg_uid = seg_uid or _nearest_segment(v, pt, config.SNAP_SEGMENT_M)
    sg = _need(v.segments, seg_uid, "Участок")
    pole = None
    for p in v.poles.values():
        if geometry.dist_m([p.lon, p.lat], pt) <= config.SNAP_POLE_M and (pole is None or geometry.dist_m(
                [p.lon, p.lat], pt) < geometry.dist_m([pole.lon, pole.lat], pt)):
            pole = p
    spans = v.spans(sg)
    open_end = min(((geometry.dist_m(sg.geom[i], pt), i) for i, uid in ((0, sg.a_uid), (-1, sg.b_uid)) if not uid),
                   default=None)
    if open_end and open_end[0] <= config.POLE_ON_LINE_M * 3 and not sg.geom[0] == sg.geom[-1]:
        i = open_end[1]
        point = sg.geom[i]
        if v.lays[spans[0 if i == 0 else -1]].code == "air":
            if pole is None:
                pole = create_pole(s, draft, point[1], point[0])
            else:
                point = [pole.lon, pole.lat]
        else:
            pole = None
        geom = list(sg.geom)
        geom[i] = point
        _check_geometry(geom)
        muff = create(s, draft, Muff, lat=point[1], lon=point[0], muff_type_id=muff_type_id,
                      pole_uid=pole.uid if pole else None, mounted_on=mounted_on or date.today())
        w = writable(s, draft, sg)
        w.geom = geom
        if pole and pole.uid not in (w.pole_uids or []):
            w.pole_uids = [*(w.pole_uids or []), pole.uid]
        if i == 0:
            w.a_uid = muff.uid
        else:
            w.b_uid = muff.uid
        return muff
    edge = min(range(len(spans)), key=lambda i: geometry.project(sg.geom[i:i + 2], pt)[0])
    if v.lays[spans[edge]].code == "air" and pole is None:
        raise DraftError("На воздушном пролёте муфта ставится на опору — кликните рядом с опорой")
    if pole is not None:
        pt = [pole.lon, pole.lat]
    _, _, on_line = geometry.project(sg.geom, pt)
    try:
        g1, g2 = geometry.split_at(sg.geom, pt if pole else on_line)
    except ValueError as e:
        raise DraftError(str(e)) from e
    muff_pt = g1[-1]
    muff = create(s, draft, Muff, lat=muff_pt[1], lon=muff_pt[0], muff_type_id=muff_type_id,
                  pole_uid=pole.uid if pole else None, mounted_on=mounted_on or date.today(), reserves={})
    old_b = sg.b_uid
    for other in v.segs_by_cable[sg.cable_uid]:
        if other.n > sg.n:
            writable(s, draft, other).n += 1
    old_geom = sg.geom
    w = writable(s, draft, sg)
    poles = list(sg.pole_uids or [])
    w.geom, w.b_uid = g1, muff.uid
    _set_spans(w, _remap_spans(old_geom, spans, g1))
    w.pole_uids = _poles_on(v, g1, set(poles))
    new = create(s, draft, Segment, cable_uid=sg.cable_uid, n=sg.n + 1, a_uid=muff.uid, b_uid=old_b, geom=g2,
                 lay_id=sg.lay_id, mark_id=sg.mark_id, pole_uids=_poles_on(v, g2, set(poles)))
    _set_spans(new, _remap_spans(old_geom, spans, g2))
    _repoint(s, draft, v, old_b, sg.uid, new.uid)
    for f in range(1, v.seg_capacity(sg) + 1):
        create(s, draft, Splice, place_uid=muff.uid, a_seg=sg.uid, a_fiber=f, b_seg=new.uid, b_fiber=f)
    return muff


def _repoint(s: Session, draft: ChangeSet, v: NetView, place: str, old_seg: str, new_seg: str) -> None:
    """В месте place ссылки на old_seg (порты кросса или сварки муфты) переводятся на new_seg."""
    obj = v.crosses.get(place) or v.muffs.get(place)
    if obj:
        field = "internal_lengths" if isinstance(obj, Cross) else "reserves"
        values = dict(getattr(obj, field) or {})
        if old_seg in values:
            values[new_seg] = values.pop(old_seg)
            setattr(writable(s, draft, obj), field, values)
    if place in v.crosses:
        for p in v.ports_by_cross.get(place, []):
            if p.seg_uid == old_seg:
                writable(s, draft, p).seg_uid = new_seg
    elif place in v.muffs:
        for sp in v.splices_by_place.get(place, []):
            if old_seg in (sp.a_seg, sp.b_seg):
                w = writable(s, draft, sp)
                if w.a_seg == old_seg:
                    w.a_seg = new_seg
                if w.b_seg == old_seg:
                    w.b_seg = new_seg


def delete_muff(s: Session, draft: ChangeSet, uid: str) -> None:
    """Удаление муфты на линии: только без отводов; два участка объединяются."""
    v = _view(s, draft)
    m = _need(v.muffs, uid, "Муфта")
    segs = v.segs_at(uid)
    if len(segs) != 2 or segs[0].cable_uid != segs[1].cable_uid:
        raise DraftError("Удалить можно только муфту без отводов (два участка одной линии)")
    s1, s2 = sorted(segs, key=lambda x: x.n)
    if s1.b_uid != uid or s2.a_uid != uid:
        raise DraftError("Неожиданный порядок участков")
    if v.seg_mark(s1).id != v.seg_mark(s2).id:
        raise DraftError("Участки имеют разные марки кабеля. Сначала согласуйте марки")
    spans = v.spans(s1) + v.spans(s2)
    w = writable(s, draft, s1)
    w.geom = s1.geom + s2.geom[1:]
    _set_spans(w, spans)
    w.b_uid = s2.b_uid
    w.pole_uids = _poles_on(v, w.geom, set(s1.pole_uids or []) | set(s2.pole_uids or []))
    _repoint(s, draft, v, s2.b_uid, s2.uid, s1.uid)
    for other in v.segs_by_cable[s1.cable_uid]:
        if other.n > s2.n:
            writable(s, draft, other).n -= 1
    for sp in v.splices_by_place.get(uid, []):
        remove(s, draft, sp)
    remove(s, draft, s2)
    remove(s, draft, m)


def add_splice(s: Session, draft: ChangeSet, muff_uid: str, a_seg: str, a_fiber: int, b_seg: str,
               b_fiber: int) -> Splice:
    v = _view(s, draft)
    m = _need(v.muffs, muff_uid, "Муфта")
    at = {sg.uid for sg in v.segs_at(muff_uid)}
    if a_seg not in at or b_seg not in at:
        raise DraftError("Участок не заведён в муфту")
    if a_seg == b_seg:
        raise DraftError("Сварка внутри одного участка невозможна")
    for sid, f in ((a_seg, a_fiber), (b_seg, b_fiber)):
        if not 1 <= f <= v.seg_capacity(v.segments[sid]):
            raise DraftError("Нет такого волокна")
        if v.splice_at(muff_uid, sid, f):
            raise DraftError(f"{v.seg_name(sid)} вол. {f} уже сварено")
    mt = v.muff_types[m.muff_type_id]
    if len(v.splices_by_place.get(muff_uid, [])) >= mt.max_splices:
        raise DraftError(f"Достигнуто максимальное число сварок для {mt.name}")
    return create(s, draft, Splice, place_uid=muff_uid, a_seg=a_seg, a_fiber=a_fiber, b_seg=b_seg, b_fiber=b_fiber)


def delete_splice(s: Session, draft: ChangeSet, splice_uid: str) -> None:
    from app.services.drafts import resolve
    sp = resolve(s, Splice, draft.id).get(splice_uid)
    if sp is None:
        raise NotFound("Сварка не найдена")
    remove(s, draft, sp)
