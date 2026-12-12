import pytest

from app.services import drafts, network, scheme
from app.services.drafts import DraftError, LockedError
from app.services.view import NetView


def by_number(d: dict, number: str):
    return next(x for x in d.values() if x.number == number)


def test_demo_network_accepted(session):
    v = NetView(session)
    assert {c.number for c in v.cables.values()} == {"Л-0001", "Л-0002", "Л-0003"}
    assert all(c.status == "work" for c in v.cables.values())
    l1 = by_number(v.cables, "Л-0001")
    segs = v.segs_by_cable[l1.uid]
    assert [s.n for s in segs] == [1, 2]
    assert v.lays[segs[1].lay_id].code == "wall"
    m = by_number(v.muffs, "М-0003") if any(x.number == "М-0003" for x in v.muffs.values()) else next(iter(v.muffs.values()))
    assert len(v.splices_by_place[m.uid]) == 16
    assert m.pole_uid is not None


def test_trace_endpoints(session):
    v = NetView(session)
    m = next(iter(v.muffs.values()))
    l1 = by_number(v.cables, "Л-0001")
    s1, s2 = v.segs_by_cable[l1.uid]
    # волокно 3 идёт насквозь: К-0001 порт 3 ⟷ К-0002 порт 3
    assert v.ends(s1.uid, 3, m.uid) == ("К-0001 · порт 3", "К-0002 · порт 3")
    # волокно 13 уходит на отвод Л-0002 вол. 1 → К-0003 порт 1
    assert v.ends(s1.uid, 13, m.uid) == ("К-0001 · порт 13", "К-0003 · порт 1")
    # волокно 15 в К-0001 не подключено
    assert v.ends(s1.uid, 15, m.uid)[0] == "К-0001 · не подключено"
    # участок 2, волокно 14 лежит концом в муфте
    assert v.ends(s2.uid, 14, m.uid)[1].endswith("лежит концом")


def test_ownership_ranges(session):
    v = NetView(session)
    l1 = by_number(v.cables, "Л-0001")
    s1 = v.segs_by_cable[l1.uid][0]
    assert v.fiber(s1.uid, 5)["owner"] == "ООО «Связь-Регион»"
    assert v.fiber(s1.uid, 14)["owner"] == "АО «Город-Телеком»"
    assert v.fiber(s1.uid, 9)["module"] == 2


def test_draft_isolation_and_accept(session, users):
    d = drafts.start(session, users["editor"])
    v = NetView(session)
    cross = by_number(v.crosses, "К-0002")
    network.update_cross(session, d, cross.uid, location="Новый шкаф")
    assert NetView(session).crosses[cross.uid].location == "настенный шкаф ШТ-1"  # действующая версия
    assert NetView(session, d.id).crosses[cross.uid].location == "Новый шкаф"
    drafts.submit(session, d)
    drafts.accept(session, d, users["admin"])
    assert NetView(session).crosses[cross.uid].location == "Новый шкаф"


def test_lock_conflict_and_force_unlock(session, users):
    v = NetView(session)
    cross = by_number(v.crosses, "К-0002")
    d1 = drafts.start(session, users["editor"])
    network.update_cross(session, d1, cross.uid, location="A")
    d2 = drafts.start(session, users["admin"])
    with pytest.raises(LockedError):
        network.update_cross(session, d2, cross.uid, location="B")
    drafts.cancel(session, d1, users["admin"], reason="Сотрудник в отпуске")
    network.update_cross(session, d2, cross.uid, location="B")


def test_cannot_delete_pole_with_muff(session, users):
    v = NetView(session)
    m = next(iter(v.muffs.values()))
    d = drafts.start(session, users["editor"])
    with pytest.raises(DraftError, match="муфта"):
        network.delete_pole(session, d, m.pole_uid)


def test_place_and_remove_muff_in_span(session, users):
    v = NetView(session)
    l1 = by_number(v.cables, "Л-0001")
    s1 = v.segs_by_cable[l1.uid][0]
    pole = by_number(v.poles, "ОП-0005")
    d = drafts.start(session, users["editor"])
    muff = network.place_muff(session, d, pole.lat, pole.lon, next(iter(v.muff_types)))
    dv = NetView(session, d.id)
    segs = dv.segs_by_cable[l1.uid]
    assert [s.n for s in segs] == [1, 2, 3]
    assert len(dv.splices_by_place[muff.uid]) == 16
    # трассировка не прервалась, порт на К-0001 остался на первом участке
    assert dv.ends(segs[0].uid, 3, muff.uid) == ("К-0001 · порт 3", "К-0002 · порт 3")
    # удаляем муфту — участки сливаются обратно
    network.delete_muff(session, d, muff.uid)
    dv = NetView(session, d.id)
    assert [s.n for s in dv.segs_by_cable[l1.uid]] == [1, 2]
    assert dv.ends(s1.uid, 3, next(m for m in dv.muffs.values()).uid) == ("К-0001 · порт 3", "К-0002 · порт 3")


def test_cross_capacity_check(session, users):
    v = NetView(session)
    k1 = by_number(v.crosses, "К-0001")  # 24 порта, заведено 16 + 8
    k4 = by_number(v.crosses, "К-0004")
    d = drafts.start(session, users["editor"])
    lay = next(iter(v.lays))
    mark = next(iter(v.marks))
    coords = [v.place_xy(k1.uid), v.place_xy(k4.uid)]
    # явно выбран заполненный кросс — отказ
    with pytest.raises(DraftError, match="Ёмкость"):
        network.create_cable(session, d, coords, mark, next(iter(v.orgs)), lay, a_uid=k1.uid, b_uid=k4.uid)
    # без выбора — в обоих зданиях создаются новые кроссы подходящей ёмкости
    cab = network.create_cable(session, d, coords, mark, next(iter(v.orgs)), lay)
    assert len(cab.new_crosses) == 2
    dv = NetView(session, d.id)
    seg = dv.segs_by_cable[cab.uid][0]
    assert seg.a_uid not in (k1.uid, k4.uid) and dv.crosses[seg.a_uid].node_uid == k1.node_uid
    assert dv.cross_capacity(seg.a_uid) >= dv.marks[mark].capacity


def test_several_crosses_in_node(session, users):
    v = NetView(session)
    m = next(iter(v.muffs.values()))
    ct24 = next(ct.id for ct in v.cross_types.values() if ct.capacity == 24)
    d = drafts.start(session, users["editor"])
    node = network.create_node(session, d, m.lat - 0.001, m.lon + 0.001, "Здание с двумя кроссами", None)
    c1 = network.create_cross(session, d, node.uid, ct24, location="Стойка 1")
    c2 = network.create_cross(session, d, node.uid, ct24, location="Стойка 2")
    coords = [[m.lon, m.lat], [node.lon, node.lat]]
    lay, mark, org = next(iter(v.lays)), next(k for k, x in v.marks.items() if x.capacity == 8), next(iter(v.orgs))
    cab = network.create_cable(session, d, coords, mark, org, lay, b_uid=c2.uid)
    dv = NetView(session, d.id)
    assert dv.segs_by_cable[cab.uid][0].b_uid == c2.uid
    assert dv.fibers_at_cross(c1.uid) == 0 and dv.fibers_at_cross(c2.uid) == 8
    # смена типа кросса: меньше заведённых волокон нельзя, достаточная ёмкость — можно
    ct8 = next(ct.id for ct in v.cross_types.values() if ct.capacity == 8)
    ct16 = next(ct.id for ct in v.cross_types.values() if ct.capacity == 16)
    network.add_port(session, d, c2.uid, 12)
    with pytest.raises(DraftError, match="номера добавленного порта"):
        network.update_cross(session, d, c2.uid, cross_type_id=ct8)
    network.update_cross(session, d, c2.uid, cross_type_id=ct16)
    assert NetView(session, d.id).cross_capacity(c2.uid) == 16


def test_mixed_spans_without_muff(session, users):
    """Линия в грунте выходит на опоры без муфты: тип прокладки задаётся по пролётам."""
    v = NetView(session)
    l3 = by_number(v.cables, "Л-0003")  # грунт, 4 пролёта
    seg = v.segs_by_cable[l3.uid][0]
    air = next(k for k, x in v.lays.items() if x.code == "air")
    ground = seg.lay_id
    poles_before = len(v.poles)
    d = drafts.start(session, users["editor"])
    _, created = network.set_span_lay(session, d, seg.uid, 2, air)
    dv = NetView(session, d.id)
    s2 = dv.segments[seg.uid]
    assert dv.spans(s2) == [ground, ground, air, ground]
    assert created == 2 and len(dv.poles) == poles_before + 2  # опоры на обоих концах воздушного пролёта
    assert len(s2.pole_uids) == 2
    assert "грунт" in dv.lay_label(s2) and "опора" in dv.lay_label(s2)
    # муфта в грунтовом пролёте делит участок; типы пролётов сохраняются по частям
    a, b = s2.geom[0], s2.geom[1]
    muff = network.place_muff(session, d, (a[1] + b[1]) / 2, (a[0] + b[0]) / 2, next(iter(dv.muff_types)))
    dv = NetView(session, d.id)
    parts = dv.segs_by_cable[l3.uid]
    assert len(parts) == 2 and dv.spans(parts[0]) == [ground] and dv.spans(parts[1]) == [ground, ground, air, ground]
    network.delete_muff(session, d, muff.uid)
    dv = NetView(session, d.id)
    assert dv.spans(dv.segs_by_cable[l3.uid][0]) == [ground, ground, ground, air, ground]
    # весь участок обратно в грунт
    network.set_span_lay(session, d, seg.uid, None, ground)
    assert NetView(session, d.id).segments[seg.uid].span_lays is None


def test_ports_any_order_and_remove(session, users):
    v = NetView(session)
    k3 = by_number(v.crosses, "К-0003")  # ёмкость 8, добавлены 1–6, заняты 1–4
    d = drafts.start(session, users["editor"])
    with pytest.raises(DraftError, match="уже добавлен"):
        network.add_port(session, d, k3.uid, 5)
    network.remove_port(session, d, k3.uid, 5)
    network.add_port(session, d, k3.uid, 8)
    assert [p.n for p in NetView(session, d.id).ports_by_cross[k3.uid]] == [1, 2, 3, 4, 6, 8]
    assert network.add_port(session, d, k3.uid).n == 5  # без номера — наименьший свободный
    with pytest.raises(DraftError, match="занят"):
        network.remove_port(session, d, k3.uid, 1)
    with pytest.raises(DraftError, match="от 1 до 8"):
        network.add_port(session, d, k3.uid, 9)


def test_air_line_auto_poles(session, users):
    import math
    v = NetView(session)
    m = next(iter(v.muffs.values()))
    ct24 = next(ct.id for ct in v.cross_types.values() if ct.capacity == 24)
    air = next(k for k, x in v.lays.items() if x.code == "air")
    mark8 = next(k for k, x in v.marks.items() if x.capacity == 8)
    gs = next(o.id for o in v.orgs.values() if "Горсвет" in o.name)
    d = drafts.start(session, users["editor"])
    k = 1 / 111320  # градусов широты в метре
    kx = k / math.cos(math.radians(m.lat))
    node = network.create_node(session, d, m.lat - 300 * k, m.lon, "Дом", None)
    network.create_cross(session, d, node.uid, ct24)
    existing = network.create_pole(session, d, m.lat - 100 * k, m.lon + 40 * kx)
    poles_before = len(NetView(session, d.id).poles)
    coords = [[m.lon, m.lat],
              [m.lon + 40 * kx + 3 * kx, m.lat - 100 * k],  # в 3 м от существующей опоры — привязка к ней
              [m.lon + 30 * kx, m.lat - 200 * k],           # пусто — новая опора
              [node.lon, node.lat]]
    cab = network.create_cable(session, d, coords, mark8, session.refs["orgs"]["sr"].id, air, pole_owner_id=gs)
    assert cab.new_poles == 1
    dv = NetView(session, d.id)
    assert len(dv.poles) == poles_before + 1
    seg = dv.segs_by_cable[cab.uid][0]
    # опора муфты в начале линии + существующая (привязка) + новая
    assert seg.pole_uids[0] == m.pole_uid and seg.pole_uids[1] == existing.uid and len(seg.pole_uids) == 3
    assert seg.geom[1] == [existing.lon, existing.lat]
    assert dv.poles[seg.pole_uids[2]].owner_id == gs


def test_muff_gets_extra_entry(session, users):
    v = NetView(session)
    m = next(iter(v.muffs.values()))  # МТОК на 4 ввода, занято 3
    ct24 = next(ct.id for ct in v.cross_types.values() if ct.capacity == 24)
    lay, mark, org = next(iter(v.lays)), next(k for k, x in v.marks.items() if x.capacity == 8), next(iter(v.orgs))
    d = drafts.start(session, users["editor"])
    for i in (1, 2):
        node = network.create_node(session, d, m.lat - 0.001 * i, m.lon + 0.001, f"Дом {i}", None)
        network.create_cross(session, d, node.uid, ct24)
        cab = network.create_cable(session, d, [[m.lon, m.lat], [node.lon, node.lat]], mark, org, lay)
        assert cab.new_entries == ([] if i == 1 else [m.number])
    dv = NetView(session, d.id)
    assert len(dv.segs_at(m.uid)) == 5 and dv.muff_entries(dv.muffs[m.uid]) == 5


def test_delete_cross_and_node(session, users):
    v = NetView(session)
    k2 = by_number(v.crosses, "К-0002")
    ct24 = next(ct.id for ct in v.cross_types.values() if ct.capacity == 24)
    d = drafts.start(session, users["editor"])
    with pytest.raises(DraftError, match="заведены линии"):
        network.delete_cross(session, d, k2.uid)
    extra = network.create_cross(session, d, k2.node_uid, ct24)
    network.add_port(session, d, extra.uid, 3)
    network.delete_cross(session, d, extra.uid)
    dv = NetView(session, d.id)
    assert extra.uid not in dv.crosses and not dv.ports_by_cross.get(extra.uid)
    with pytest.raises(DraftError, match="есть кроссы"):
        network.delete_node(session, d, k2.node_uid)
    node = network.create_node(session, d, 56.0, 37.2, "Пустое", None)
    network.delete_node(session, d, node.uid)
    assert node.uid not in NetView(session, d.id).nodes


def test_splice_rules(session, users):
    v = NetView(session)
    m = next(iter(v.muffs.values()))
    s1 = v.segs_at(m.uid)[0]
    d = drafts.start(session, users["editor"])
    other = [s for s in v.segs_at(m.uid) if s.uid != s1.uid][0]
    with pytest.raises(DraftError, match="уже сварено"):
        network.add_splice(session, d, m.uid, s1.uid, 1, other.uid, 1)


def test_scheme_renders(session):
    import re
    v = NetView(session)
    m = next(iter(v.muffs.values()))
    svg = scheme.render(v, m.uid)
    assert svg.startswith("<svg") and svg.count('class="conn"') == 16
    # только прямые углы: пути состоят из M/H/V, без кривых
    paths = re.findall(r'<path class="o" d="([^"]+)"', svg)
    assert paths and all(re.fullmatch(r"M[\d. ]+(?:[HV][\d.]+)*", d) for d in paths)
    # у соединений со сдвигом по высоте — разные вертикальные дорожки
    lanes = [re.search(r"H([\d.]+)V", d).group(1) for d in paths if "V" in d]
    assert len(lanes) == len(set(lanes))
    k1 = by_number(v.crosses, "К-0001")
    assert scheme.render(v, k1.uid).count('class="conn"') == 22
