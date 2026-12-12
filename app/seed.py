"""Начальное наполнение: справочники, пользователи, демонстрационная сеть.

    python -m app.seed            # справочники + пользователи + демо-сеть
    python -m app.seed --no-demo  # без демо-сети

Демо-сеть строится через обычные операции черновика и принимается администратором.
Пароли пользователей по умолчанию — только для разработки, смените их в админке.
"""
from __future__ import annotations

import math
import sys
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import hash_password
from app.models import (
    CableMark, ColorScheme, ConnectorType, CrossType, FiberType, LayType, MuffType, Organization, PoleType, User,
)
from app.services import drafts, network
from app.services.view import NetView

COLORS_12 = [
    ("синий", "#1f5fd1"), ("оранжевый", "#f08a1c"), ("зелёный", "#2e9e44"), ("коричневый", "#7a4a22"),
    ("серый", "#8e959c"), ("белый", "#ffffff"), ("красный", "#d6302a"), ("чёрный", "#1a1a1a"),
    ("жёлтый", "#f2d21b"), ("фиолетовый", "#7b3fb5"), ("розовый", "#f08fb4"), ("бирюзовый", "#19b5b0"),
]
DEV_USERS = [("admin", "Иванова А. В.", "admin", "admin"), ("editor", "Петров И. С.", "editor", "editor"),
             ("viewer", "Смирнова О. П.", "viewer", "viewer")]


def seed_refs(s: Session) -> dict:
    if s.scalar(select(LayType)):
        return {}
    cs = ColorScheme(name="12 цветов (ГОСТ/МЭК)", colors=[{"name": n, "hex": h, "mark": False} for n, h in COLORS_12])
    s.add(cs)
    g652 = FiberType(code="G.652.D", mode="SM")
    s.add_all([g652, FiberType(code="G.657.A1", mode="SM"), FiberType(code="G.655", mode="SM"),
               FiberType(code="OM3", mode="MM")])
    s.flush()
    marks = {
        "16": CableMark(name="ОКА-М4П-16 (2×8)", manufacturer="—", fiber_type_id=g652.id, modules=2, per_module=8,
                        module_scheme_id=cs.id, fiber_scheme_id=cs.id, allowed_lay=["air", "wall"], diameter_mm=8.5,
                        tensile_kn=4.0),
        "8": CableMark(name="ОКБ-М-8 (1×8)", manufacturer="—", fiber_type_id=g652.id, modules=1, per_module=8,
                       module_scheme_id=cs.id, fiber_scheme_id=cs.id, allowed_lay=["ground", "wall"],
                       diameter_mm=7.0),
        "48": CableMark(name="ОКЛ-48 (4×12)", manufacturer="—", fiber_type_id=g652.id, modules=4, per_module=12,
                        module_scheme_id=cs.id, fiber_scheme_id=cs.id, allowed_lay=["ground"], diameter_mm=11.0),
        "96": CableMark(name="ОКГ-96 (8×12)", manufacturer="—", fiber_type_id=g652.id, modules=8, per_module=12,
                        module_scheme_id=cs.id, fiber_scheme_id=cs.id, allowed_lay=["ground"], diameter_mm=13.5),
    }
    s.add_all(marks.values())
    conn = {f"{n}/{p}": ConnectorType(name=n, polish=p)
            for n, p in [("SC", "UPC"), ("SC", "APC"), ("LC", "UPC"), ("LC", "APC"), ("FC", "UPC"), ("ST", "UPC")]}
    s.add_all(conn.values())
    s.flush()
    crosses = {cap: CrossType(name=f"ШКОС-{cap}", capacity=cap, mounting="стоечный 19\"" if cap >= 24 else "настенный",
                              default_connector_id=conn["SC/UPC"].id) for cap in (8, 16, 24, 48, 96)}
    s.add_all(crosses.values())
    muffs = {"mtok": MuffType(name="МТОК-В3/216", manufacturer="—", entries=4, max_splices=216,
                              purpose="разветвительная"),
             "small": MuffType(name="МТОК-Л6/108", manufacturer="—", entries=2, max_splices=108, purpose="проходная")}
    s.add_all(muffs.values())
    s.add_all([PoleType(name="ж/б СВ-95, ЛЭП 0,4 кВ", material="ж/б", purpose="ЛЭП 0,4 кВ"),
               PoleType(name="ж/б СВ-110, ЛЭП 10 кВ", material="ж/б", purpose="ЛЭП 10 кВ"),
               PoleType(name="деревянная, связь", material="дерево", purpose="связь")])
    lays = {"air": LayType(code="air", name="Опора", color="#1f2328", weight=3.2),
            "ground": LayType(code="ground", name="Грунт", color="#8b4d17", weight=3.2, dash="7 5"),
            "wall": LayType(code="wall", name="Стена", color="#6a3db0", weight=3.2, dash="1.5 4")}
    s.add_all(lays.values())
    orgs = {"sr": Organization(name="ООО «Связь-Регион»", short_name="Связь-Регион"),
            "gt": Organization(name="АО «Город-Телеком»", short_name="Город-Телеком"),
            "gs": Organization(name="МУП «Горсвет»", short_name="Горсвет", owns_cables=False, owns_poles=True)}
    s.add_all(orgs.values())
    s.flush()
    return {"marks": marks, "conn": conn, "crosses": crosses, "muffs": muffs, "lays": lays, "orgs": orgs}


def seed_users(s: Session) -> None:
    for login, name, role, pwd in DEV_USERS:
        if not s.scalar(select(User).where(User.login == login)):
            s.add(User(login=login, full_name=name, role=role, password_hash=hash_password(pwd)))
    s.flush()


# Демо-сеть задаётся в метрах от опорной точки (x — на восток, y — на юг), как в прототипе.
LON0, LAT0 = 37.2000, 56.0000


def ll(x: float, y: float) -> list[float]:
    return [LON0 + x / (math.cos(math.radians(LAT0)) * 111320), LAT0 - y / 111320]


def seed_demo(s: Session, r: dict) -> None:
    admin = s.scalar(select(User).where(User.login == "admin"))
    editor = s.scalar(select(User).where(User.login == "editor"))
    d = drafts.start(s, editor, "Демонстрационная сеть")
    pt = s.scalar(select(PoleType))
    gs, sr, gt = r["orgs"]["gs"].id, r["orgs"]["sr"].id, r["orgs"]["gt"].id
    lays, marks = r["lays"], r["marks"]

    nodes = {}
    for key, name, addr, x, y, cap, conn, room, loc in [
        ("u1", "АТС-2", "пер. Почтовый, 3", 150, 330, 24, "SC/UPC", "Аппаратная", "стойка 3, юнит 22"),
        ("u2", "Жилой дом", "ул. Садовая, 18", 1010, 575, 16, "SC/UPC", "Подвал", "настенный шкаф ШТ-1"),
        ("u3", "БЦ «Север»", "ул. Заводская, 41", 880, 885, 8, "SC/APC", "Серверная 104", "1 этаж, стойка 1"),
        ("u4", "Школа № 7", "ул. Лесная, 2", 430, 80, 8, "SC/UPC", "Кабинет информатики", "2 этаж, настенный шкаф"),
    ]:
        lon, lat = ll(x, y)
        n = network.create_node(s, d, lat, lon, name, addr)
        c = network.create_cross(s, d, n.uid, r["crosses"][cap].id, r["conn"][conn].id, loc, room=room)
        nodes[key] = c.uid

    poles = []
    for x in (200, 300, 400, 500, 600, 690, 790, 890, 970, 1110, 1210, 1310):
        lon, lat = ll(x, 448)
        poles.append(network.create_pole(s, d, lat, lon, pt.id, gs).uid)

    # Л-0001: К-0001 → по опорам → стена дома → К-0002
    route = [ll(150, 330)] + [ll(x, 448) for x in (200, 300, 400, 500, 600, 690, 790, 890, 970)] + \
            [ll(989, 497), ll(989, 560), ll(1010, 575)]
    # опоры уже поставлены; вершины у стены дома — не опоры, их тип прокладки поменяется ниже
    l1 = network.create_cable(s, d, route, marks["16"].id, sr, lays["air"].id, year=2024, auto_poles=False,
                              a_uid=nodes["u1"], b_uid=nodes["u2"])
    for _ in range(24):
        network.add_port(s, d, nodes["u1"])
    seg1 = NetView(s, d.id).segs_by_cable[l1.uid][0].uid
    for f in range(1, 15):
        network.connect_port(s, d, nodes["u1"], f, seg1, f)

    lon, lat = ll(970, 448)
    muff = network.place_muff(s, d, lat, lon, r["muffs"]["mtok"].id)
    v = NetView(s, d.id)
    seg2 = v.segs_by_cable[l1.uid][1].uid
    network.update_segment(s, d, seg2, lay_id=lays["wall"].id)
    for _ in range(12):
        network.add_port(s, d, nodes["u2"])
    for f in range(1, 11):
        network.connect_port(s, d, nodes["u2"], f, seg2, f)
    network.set_port_connector(s, d, nodes["u2"], 12, r["conn"]["LC/UPC"].id)

    # Л-0002: отвод от муфты в грунте до БЦ «Север»
    l2 = network.create_cable(s, d, [ll(970, 448), ll(1066, 488), ll(1066, 742), ll(900, 742), ll(880, 885)],
                              marks["8"].id, gt, lays["ground"].id, year=2025, b_uid=nodes["u3"])
    v = NetView(s, d.id)
    br = v.segs_by_cable[l2.uid][0].uid
    for sp in list(v.splices_by_place[muff.uid]):
        if sp.a_fiber >= 13:
            network.delete_splice(s, d, sp.uid)
    for f in range(13, 17):
        network.add_splice(s, d, muff.uid, seg1, f, br, f - 12)
    for _ in range(6):
        network.add_port(s, d, nodes["u3"])
    for f in range(1, 5):
        network.connect_port(s, d, nodes["u3"], f, br, f)

    # Л-0003: К-0001 → К-0004 в грунте
    l3 = network.create_cable(s, d, [ll(150, 330), ll(235, 282), ll(235, 160), ll(430, 160), ll(430, 80)],
                              marks["8"].id, sr, lays["ground"].id, year=2023, a_uid=nodes["u1"], b_uid=nodes["u4"])
    s3 = NetView(s, d.id).segs_by_cable[l3.uid][0].uid
    for f in range(1, 9):
        network.connect_port(s, d, nodes["u1"], 16 + f, s3, f)
    for _ in range(8):
        network.add_port(s, d, nodes["u4"])
    for f in range(1, 9):
        network.connect_port(s, d, nodes["u4"], f, s3, f)

    network.set_ownership(s, d, l1.uid, 13, 16, gt, "Договор аренды № 14/26")
    v = NetView(s, d.id)
    m = v.muffs[muff.uid]
    w = drafts.writable(s, d, m)
    w.reserves = {seg1: 15, seg2: 15, br: 10}
    w.mounted_on = date(2025, 5, 14)

    drafts.submit(s, d)
    drafts.accept(s, d, admin)


def main() -> None:
    from app.db import SessionLocal
    with SessionLocal() as s:
        r = seed_refs(s)
        seed_users(s)
        if r and "--no-demo" not in sys.argv:
            seed_demo(s, r)
        s.commit()
    print("Готово. Пользователи для разработки: admin/admin, editor/editor, viewer/viewer — смените пароли.")


if __name__ == "__main__":
    main()
