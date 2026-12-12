import re

import pytest
from fastapi.testclient import TestClient

from app.db import Base, SessionLocal, engine
from app.seed import seed_demo, seed_refs, seed_users


@pytest.fixture()
def client():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with SessionLocal() as s:
        r = seed_refs(s)
        seed_users(s)
        seed_demo(s, r)
        s.commit()
    from app.main import app
    with TestClient(app) as c:
        yield c


def login(c: TestClient, who: str) -> str:
    page = c.get("/login").text
    tok = re.search(r'name="csrf" content="([^"]+)"', page).group(1)
    r = c.post("/login", data={"login": who, "password": who, "csrf": tok, "next": "/"}, follow_redirects=False)
    assert r.status_code == 303
    return re.search(r'name="csrf" content="([^"]+)"', c.get("/").text).group(1)


def test_requires_login(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login")
    assert client.get("/api/geo").status_code == 401


def test_wrong_password(client):
    tok = re.search(r'name="csrf" content="([^"]+)"', client.get("/login").text).group(1)
    r = client.post("/login", data={"login": "admin", "password": "x", "csrf": tok})
    assert "Неверный логин или пароль" in r.text


def test_map_geo_cards_pdf(client):
    login(client, "viewer")
    assert "leaflet" in client.get("/").text
    fc = client.get("/api/geo").json()
    kinds = {f["properties"]["kind"] for f in fc["features"]}
    assert kinds == {"segment", "pole", "muff", "node"}
    muff = next(f["properties"] for f in fc["features"] if f["properties"]["kind"] == "muff")
    node = next(f["properties"] for f in fc["features"] if f["properties"]["kind"] == "node")
    seg = next(f["properties"] for f in fc["features"] if f["properties"]["kind"] == "segment")
    card = client.get(f"/cards/muff/{muff['uid']}").text
    assert "Схема разварки" in card and 'class="conn"' in card
    for tab in ("props", "jour"):
        assert client.get(f"/cards/muff/{muff['uid']}?tab={tab}").status_code == 200
    ncard = client.get(f"/cards/node/{node['uid']}").text
    assert "Кроссы по помещениям" in ncard and node["crosses"][0]["number"] in ncard
    for tab in ("props", "jour"):
        assert client.get(f"/cards/node/{node['uid']}?tab={tab}").status_code == 200
    cross = node["crosses"][0]["uid"]
    for tab in ("scheme", "props", "jour"):
        assert client.get(f"/cards/cross/{cross}?tab={tab}").status_code == 200
    for tab in ("info", "fibers", "jour"):
        assert client.get(f"/cards/cable/{seg['cable_uid']}?tab={tab}").status_code == 200
    pdf = client.get(f"/cards/muff/{muff['uid']}/pdf")
    assert pdf.status_code == 200 and ("Паспорт муфты" in pdf.text or pdf.headers["content-type"] == "application/pdf")
    assert client.get("/api/search?q=К-00").json()


def test_viewer_cannot_edit(client):
    tok = login(client, "viewer")
    r = client.post("/api/poles", json={"lat": 56, "lon": 37.2}, headers={"X-CSRF-Token": tok})
    assert r.status_code == 403


def test_csrf_required(client):
    login(client, "editor")
    assert client.post("/api/poles", json={"lat": 56, "lon": 37.2}).status_code == 403


def test_editor_draft_flow_and_admin_accept(client):
    tok = login(client, "editor")
    h = {"X-CSRF-Token": tok}
    assert client.post("/api/poles", json={"lat": 56, "lon": 37.2}, headers=h).status_code == 400  # без черновика
    client.post("/drafts", data={"csrf": tok, "title": "Тест"})
    r = client.post("/api/poles", json={"lat": 56.001, "lon": 37.201}, headers=h)
    assert r.status_code == 200, r.text
    fc = client.get("/api/geo").json()
    muff = next(f["properties"] for f in fc["features"] if f["properties"]["kind"] == "muff")
    card = client.get(f"/cards/muff/{muff['uid']}").text
    ends = re.findall(r'class="end free" data-end="([^"]+)"', card)
    a = next(e for e in ends if e.endswith(":13"))
    b = next(e for e in ends if e.endswith(":5") and e.split(":")[0] != a.split(":")[0])
    r = client.post("/api/splices", json={"muff_uid": muff["uid"], "a": a, "b": b}, headers=h)
    assert r.status_code == 200, r.text
    did = re.search(r'href="/drafts/(\d+)"', client.get("/").text).group(1)
    client.post(f"/drafts/{did}/submit", data={"csrf": tok})
    assert "Добавлено: Опора" in client.get(f"/drafts/{did}").text
    client.post("/logout", data={"csrf": tok})
    tok = login(client, "admin")
    client.post(f"/drafts/{did}/accept", data={"csrf": tok})
    assert "Принят" in client.get(f"/drafts/{did}").text
    jour = client.get(f"/cards/muff/{muff['uid']}?tab=jour").text
    assert "Сварка" in jour


def test_admin_panel(client):
    login(client, "admin")
    assert client.get("/admin/").status_code == 200
    assert client.get("/admin/cable-mark/list").status_code == 200


def test_review_role_and_incomplete_line(client):
    tok = login(client, "editor")
    h = {"X-CSRF-Token": tok}
    refs = client.get("/api/refs").json()
    assert refs["cable_owners"] and refs["pole_owners"]
    assert {o["id"] for o in refs["cable_owners"]}.isdisjoint(o["id"] for o in refs["pole_owners"])
    client.post("/drafts", data={"csrf": tok, "title": "Незавершённая линия"})
    did = re.search(r'href="/drafts/(\d+)"', client.get("/").text).group(1)
    nodes = [f for f in client.get("/api/geo").json()["features"] if f["properties"]["kind"] == "node"]
    a, b = [f["geometry"]["coordinates"] for f in nodes[:2]]
    mark = next(m for m in refs["marks"] if m["capacity"] == 8)
    ground = next(x["id"] for x in refs["lays"] if x["code"] == "ground")
    result = client.post("/api/cables", headers=h, json={"coords": [a, [37.4, 56.1]], "mark_id": mark["id"],
                                                        "owner_id": refs["cable_owners"][0]["id"], "lay_id": ground})
    assert result.status_code == 200, result.text
    uid = result.json()["uid"]
    seg = next(f["properties"] for f in client.get("/api/geo").json()["features"]
               if f["properties"].get("cable_uid") == uid)
    assert seg["unfinished"] == [-1]
    result = client.post(f"/drafts/{did}/submit", data={"csrf": tok}, follow_redirects=False)
    assert result.headers["location"] == "/?errors=1"
    assert "конец не привязан" in client.get(f"/drafts/{did}").text
    result = client.patch(f"/api/segments/{seg['uid']}", headers=h, json={"coords": [a, b], "moved_index": 1})
    assert result.status_code == 200, result.text
    client.post(f"/drafts/{did}/submit", data={"csrf": tok})
    assert "На проверке" in client.get(f"/drafts/{did}").text
    assert client.patch(f"/api/segments/{seg['uid']}", headers=h, json={"reserve_m": 2}).status_code == 403

    tok = login(client, "viewer")
    assert "/drafts" not in client.get("/").text
    assert client.get("/drafts").status_code == 403
    tok = login(client, "admin")
    assert "Незавершённая линия" in client.get("/drafts").text
    client.post(f"/drafts/{did}/open", data={"csrf": tok})
    assert 'data-edit="1"' in client.get("/").text
    assert client.patch(f"/api/segments/{seg['uid']}", headers={"X-CSRF-Token": tok},
                        json={"reserve_m": 2}).status_code == 200
    assert "Администратор внёс правки" in client.get(f"/drafts/{did}").text
    client.post(f"/drafts/{did}/accept", data={"csrf": tok})
    assert "Принят" in client.get(f"/drafts/{did}").text


def test_admin_create_lay_and_owner_lists(client):
    login(client, "admin")
    form = client.get("/admin/lay-type/create")
    assert form.status_code == 200 and "На карту" in form.text
    response = client.post("/admin/lay-type/create", data={"code": "collector", "name": "Коллектор",
                                                          "color": "#007a79", "weight": "3.5", "dash": "",
                                                          "save": "Save"}, follow_redirects=False)
    assert response.status_code in (302, 303), response.text
    assert any(x["code"] == "collector" for x in client.get("/api/refs").json()["lays"])
    assert "Связь-Регион" in client.get("/admin/cable-owners/list").text
    assert "Связь-Регион" not in client.get("/admin/pole-owners/list").text
    assert "Горсвет" in client.get("/admin/pole-owners/list").text


def test_moving_shared_vertex_requires_confirmation(client):
    tok = login(client, "editor")
    h = {"X-CSRF-Token": tok}
    client.post("/drafts", data={"csrf": tok})
    features = client.get("/api/geo").json()["features"]
    muff = next(f for f in features if f["properties"]["kind"] == "muff")
    point = muff["geometry"]["coordinates"]
    adjacent = [f for f in features if f["geometry"]["type"] == "LineString"
                and point in (f["geometry"]["coordinates"][0], f["geometry"]["coordinates"][-1])]
    line = adjacent[0]
    coords = list(line["geometry"]["coordinates"])
    index = coords.index(point)
    destination = [point[0] + .0002, point[1]]
    coords[index] = destination
    url = f"/api/segments/{line['properties']['uid']}"
    payload = {"coords": coords, "moved_index": index, "version": line["properties"]["version"]}
    preview = client.patch(url, headers=h, json=payload)
    assert preview.status_code == 409 and preview.json()["affected"]
    assert client.get("/api/geo").json()["features"] == features
    result = client.patch(url, headers=h, json={**payload, "confirmed": preview.json()["affected"]})
    assert result.status_code == 200, result.text
    updated = {f["properties"]["uid"]: f for f in client.get("/api/geo").json()["features"]}
    assert updated[muff["properties"]["uid"]]["geometry"]["coordinates"] == destination
    assert all(destination in updated[f["properties"]["uid"]]["geometry"]["coordinates"] for f in adjacent)
    assert all(updated[f["properties"]["uid"]]["properties"]["draft"] for f in adjacent)


def test_card_edits_and_fiber_links(client):
    tok = login(client, "editor")
    h = {"X-CSRF-Token": tok}
    client.post("/drafts", data={"csrf": tok})
    features = client.get("/api/geo").json()["features"]
    node = next(f["properties"] for f in features if f["properties"]["kind"] == "node" and f["properties"]["name"] == "АТС-2")
    uid = node["crosses"][0]["uid"]
    refs = client.get("/api/refs").json()
    assert "АТС-2 — Жилой дом" in client.get(f"/cards/cross/{uid}").text
    assert 'data-focus=' in client.get(f"/cards/cross/{uid}").text
    connector = next(x["id"] for x in refs["connectors"] if x["name"] == "LC/UPC")
    assert client.patch(f"/api/crosses/{uid}", headers=h, json={"connector_id": connector}).status_code == 200
    assert "LC/UPC" in client.get(f"/cards/cross/{uid}?tab=props").text
    seg = next(f["properties"] for f in features if f["properties"]["kind"] == "segment"
               and f["properties"]["number"] == "Л-0001" and f["properties"]["n"] == 1)
    assert client.put(f"/api/places/{uid}/entries/{seg['uid']}", headers=h, json={"meters": 42.5}).status_code == 200
    assert "42.5" in client.get(f"/cards/cross/{uid}?tab=props").text
    muff = next(f["properties"] for f in features if f["properties"]["kind"] == "muff")
    assert client.patch(f"/api/muffs/{muff['uid']}", headers=h, json={"number": "М-15"}).status_code == 200
    assert "М-15" in client.get(f"/cards/muff/{muff['uid']}").text
    assert client.put(f"/api/places/{muff['uid']}/entries/{seg['uid']}", headers=h, json={"meters": 36}).status_code == 200
    assert "36.0" in client.get(f"/cards/muff/{muff['uid']}?tab=props").text
    larger = next(x["id"] for x in refs["marks"] if x["capacity"] == 48)
    assert client.patch(f"/api/segments/{seg['uid']}", headers=h, json={"mark_id": larger}).status_code == 400
    card = client.get(f"/cards/cable/{seg['cable_uid']}").text
    lease_id = re.search(r'data-edit-lease="([^"]+)"', card).group(1)
    assert client.patch(f"/api/ownership/{lease_id}", headers=h, json={
        "f_from": 13, "f_to": 16, "org_id": refs["cable_owners"][0]["id"], "basis": "Новый договор",
        "date_from": "2026-01-01", "date_to": "2026-12-01",
    }).status_code == 200
    assert "Новый договор" in client.get(f"/cards/cable/{seg['cable_uid']}").text
