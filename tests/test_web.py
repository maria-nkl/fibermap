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
