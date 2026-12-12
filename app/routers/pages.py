"""HTML-страницы: вход, карта, карточки (htmx-фрагменты), PDF, черновики."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import config
from app.auth import can_edit_draft, can_view_draft, check_csrf, csrf_token, current_draft, current_user, require_admin, require_editor, \
    verify_password
from app.db import get_session
from app.models import CABLE_STATUSES, ROLES, AuditLog, ChangeSet, User
from app.services import drafts, geometry, scheme, validation
from app.services.describe import review_groups
from app.services.view import NetView

router = APIRouter()
templates = Jinja2Templates(directory=config.BASE_DIR / "app" / "templates")
templates.env.globals.update(ROLES=ROLES, CABLE_STATUSES=CABLE_STATUSES)


def render(request: Request, name: str, s: Session | None = None, user: User | None = None, **ctx) -> HTMLResponse:
    draft = current_draft(request, s, user) if (s is not None and user is not None) else None
    flash = request.session.pop("flash", None) if not name.startswith("card_") else None
    return templates.TemplateResponse(request, name, {"user": user, "draft": draft, "csrf": csrf_token(request),
                                                      "flash": flash, **ctx})


def back(request: Request, default: str = "/") -> RedirectResponse:
    ref = request.headers.get("referer") or default
    return RedirectResponse(ref, status_code=303)


# --------------------------------------------------------------------------- вход
@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "/"):
    return render(request, "login.html", next=next, error=None)


@router.post("/login", dependencies=[Depends(check_csrf)])
def login(request: Request, login: str = Form(), password: str = Form(), next: str = Form("/"),
          s: Session = Depends(get_session)):
    u = s.scalar(select(User).where(User.login == login.strip()))
    if not u or u.is_blocked or u.is_deleted or not verify_password(password, u.password_hash):
        return render(request, "login.html", next=next, error="Неверный логин или пароль")
    request.session.clear()
    request.session["uid"] = u.id
    s.add(AuditLog(user_id=u.id, object_uid="login", text=f"Вход: {u.login}"))
    s.commit()
    return RedirectResponse(next if next.startswith("/") else "/", status_code=303)


@router.post("/logout", dependencies=[Depends(check_csrf)])
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


# --------------------------------------------------------------------------- карта
@router.get("/", response_class=HTMLResponse)
def map_page(request: Request, s: Session = Depends(get_session), user: User = Depends(current_user)):
    d = current_draft(request, s, user)
    return render(request, "map.html", s, user, editable=can_edit_draft(user, d),
                  problems=validation.issues(s, d) if d else [], show_errors=request.query_params.get("errors") == "1",
                  groups=review_groups(s, d) if d else [])


@router.get("/draft-panel", response_class=HTMLResponse)
def draft_panel(request: Request, s: Session = Depends(get_session), user: User = Depends(require_editor)):
    d = current_draft(request, s, user) or _404()
    return render(request, "_draft_panel.html", s, user, groups=review_groups(s, d),
                  problems=validation.issues(s, d), show_errors=False)


# --------------------------------------------------------------------------- карточки
def _card_ctx(request: Request, s: Session, user: User, uid: str):
    d = current_draft(request, s, user)
    v = NetView(s, d.id if d else None)
    editable = can_edit_draft(user, d)
    lock = drafts.lock_owner(s, uid)
    journal = list(s.scalars(select(AuditLog).where(AuditLog.object_uid == uid).order_by(AuditLog.id.desc())))
    return d, v, editable, lock, journal


@router.get("/cards/muff/{uid}", response_class=HTMLResponse)
def muff_card(uid: str, request: Request, tab: str = "scheme", s: Session = Depends(get_session),
              user: User = Depends(current_user)):
    d, v, editable, lock, journal = _card_ctx(request, s, user, uid)
    m = v.muffs.get(uid) or _404()
    segs = v.segs_at(uid)
    mt = v.muff_types[m.muff_type_id]
    total = sum(v.seg_capacity(sg) for sg in segs)
    spl = len(v.splices_by_place.get(uid, []))
    return render(request, "card_muff.html", s, user, v=v, m=m, mt=mt, segs=segs, tab=tab, editable=editable,
                  lock=lock, journal=journal, svg=scheme.render(v, uid) if tab == "scheme" else "",
                  pole=v.poles.get(m.pole_uid), stats={"spl": spl, "loose": total - 2 * spl,
                                                       "lines": len({sg.cable_uid for sg in segs})})


@router.get("/cards/node/{uid}", response_class=HTMLResponse)
def node_card(uid: str, request: Request, tab: str = "crosses", s: Session = Depends(get_session),
              user: User = Depends(current_user)):
    """Карточка здания: кроссы, сгруппированные по помещениям."""
    d, v, editable, lock, journal = _card_ctx(request, s, user, uid)
    n = v.nodes.get(uid) or _404()
    crosses = sorted((c for c in v.crosses.values() if c.node_uid == uid), key=lambda c: c.number)
    rooms: dict[str, list] = {}
    for c in crosses:
        ports = v.ports_by_cross.get(c.uid, [])
        cap = v.cross_capacity(c.uid)
        used = sum(1 for p in ports if p.seg_uid)
        rooms.setdefault(c.room or "Помещение не указано", []).append({
            "c": c, "type": v.cross_types[c.cross_type_id], "cap": cap, "used": used, "added": len(ports),
            "fibers": v.fibers_at_cross(c.uid), "lines": sorted({v.cables[sg.cable_uid].number for sg in v.segs_at(c.uid)}),
            "lock": drafts.lock_owner(s, c.uid)})
    room_names = sorted(rooms, key=lambda r: (r == "Помещение не указано", r))
    # журнал здания + его кроссов
    uids = [uid] + [c.uid for c in crosses]
    journal = list(s.scalars(select(AuditLog).where(AuditLog.object_uid.in_(uids)).order_by(AuditLog.id.desc())))
    return render(request, "card_node.html", s, user, v=v, n=n, rooms=rooms, room_names=room_names, tab=tab,
                  editable=editable, lock=lock, journal=journal, total=len(crosses))


@router.get("/cards/cross/{uid}", response_class=HTMLResponse)
def cross_card(uid: str, request: Request, tab: str = "scheme", s: Session = Depends(get_session),
               user: User = Depends(current_user)):
    d, v, editable, lock, journal = _card_ctx(request, s, user, uid)
    c = v.crosses.get(uid) or _404()
    ports = v.ports_by_cross.get(uid, [])
    cap = v.cross_capacity(uid)
    by_n = {p.n: p for p in ports}
    grid = []
    for n in range(1, cap + 1):
        p = by_n.get(n)
        if p is None:
            grid.append({"n": n, "state": "na"})
        elif p.seg_uid:
            fi = v.fiber(p.seg_uid, p.fiber)
            grid.append({"n": n, "state": "occ", "connector_id": p.connector_id, "hex": fi["hex"], "fiber": p.fiber,
                         "title": f"Порт {n} · {v.cable_label(v.segments[p.seg_uid].cable_uid)}, волокно {p.fiber} ({fi['name']}) · "
                                  f"{v.port_connector(c, p)}",
                         "conn": v.port_connector(c, p), "over": p.connector_id is not None})
        else:
            grid.append({"n": n, "state": "free", "connector_id": p.connector_id, "conn": v.port_connector(c, p), "over": p.connector_id is not None,
                         "title": f"Порт {n} свободен · {v.port_connector(c, p)}"})
    siblings = sorted((x for x in v.crosses.values() if x.node_uid == c.node_uid), key=lambda x: x.number)
    return render(request, "card_cross.html", s, user, v=v, c=c, siblings=siblings, node=v.nodes.get(c.node_uid),
                  ct=v.cross_types[
        c.cross_type_id], tab=tab, editable=editable, lock=lock, journal=journal, grid=grid, cap=cap,
                  used=sum(1 for p in ports if p.seg_uid), added=len(ports), fibers=v.fibers_at_cross(uid),
                  svg=scheme.render(v, uid) if tab == "scheme" else "", segs=v.segs_at(uid))


@router.get("/cards/cable/{uid}", response_class=HTMLResponse)
def cable_card(uid: str, request: Request, tab: str = "info", s: Session = Depends(get_session),
               user: User = Depends(current_user)):
    d, v, editable, lock, journal = _card_ctx(request, s, user, uid)
    c = v.cables.get(uid) or _404()
    segs = v.segs_by_cable.get(uid, [])
    seg_rows = [{"sg": sg, "len": round(geometry.length_m(sg.geom)), "lay": v.lay_label(sg, with_len=True),
                 "poles": [v.poles[p].number for p in sg.pole_uids or [] if p in v.poles]} for sg in segs]
    fibers = []
    if segs:
        first = segs[0]
        for f in range(1, v.seg_capacity(first) + 1):
            fi = v.fiber(first.uid, f)
            far, here = v.ends(first.uid, f, first.a_uid)
            fibers.append({"f": f, **fi, "a": here, "b": far})
    return render(request, "card_cable.html", s, user, v=v, c=c, segs=seg_rows, fibers=fibers, tab=tab,
                  editable=editable, lock=lock, journal=journal, mark=v.marks[c.mark_id],
                  owns=v.own_by_cable.get(uid, []), total=round(sum(v.seg_length(sg) for sg in segs)),
                  lease_capacity=min((v.seg_capacity(sg) for sg in segs), default=v.marks[c.mark_id].capacity))


def _404():
    raise HTTPException(404, "Объект не найден")


# --------------------------------------------------------------------------- PDF
@router.get("/cards/{kind}/{uid}/pdf")
def card_pdf(kind: str, uid: str, request: Request, s: Session = Depends(get_session),
             user: User = Depends(current_user)):
    v = NetView(s)  # в PDF всегда действующая версия
    if kind == "muff":
        obj = v.muffs.get(uid) or _404()
        rows = [{"n": i + 1, "a": v.seg_name(sp.a_seg), "af": sp.a_fiber, "ac": v.fiber(sp.a_seg, sp.a_fiber),
                 "b": v.seg_name(sp.b_seg), "bf": sp.b_fiber, "bc": v.fiber(sp.b_seg, sp.b_fiber)}
                for i, sp in enumerate(v.splices_by_place.get(uid, []))]
        meta = [("Муфта", obj.number), ("Тип", v.muff_types[obj.muff_type_id].name),
                ("Опора", v.poles[obj.pole_uid].number if obj.pole_uid in v.poles else "—"),
                ("Дата монтажа", obj.mounted_on.strftime("%d.%m.%Y") if obj.mounted_on else "—"),
                ("Вводы", ", ".join(v.seg_name(sg.uid) for sg in v.segs_at(uid))), ("Сварок", str(len(rows)))]
    elif kind == "cross":
        obj = v.crosses.get(uid) or _404()
        node = v.nodes[obj.node_uid]
        rows = [{"n": p.n, "conn": v.port_connector(obj, p), "seg": v.seg_name(p.seg_uid) if p.seg_uid else "—",
                 "f": p.fiber or "", "c": v.fiber(p.seg_uid, p.fiber) if p.seg_uid else None,
                 "far": v.far(p.seg_uid, p.fiber, uid) if p.seg_uid else "свободен"}
                for p in v.ports_by_cross.get(uid, [])]
        meta = [("Кросс", obj.number), ("Тип", v.cross_types[obj.cross_type_id].name),
                ("Здание", f"{node.number} {node.name or ''}, {node.address or ''}"),
                ("Помещение / место", ", ".join(x for x in (obj.room, obj.location) if x) or "—"),
                ("Ёмкость", str(v.cross_capacity(uid))), ("Занято портов", str(sum(1 for p in v.ports_by_cross.get(
                    uid, []) if p.seg_uid)))]
    else:
        _404()
    from datetime import datetime  # noqa: PLC0415
    html = templates.get_template("pdf.html").render(kind=kind, obj=obj, meta=meta, rows=rows,
                                                     svg=scheme.render(v, uid, interactive=False),
                                                     now=datetime.now().strftime("%d.%m.%Y %H:%M"))
    try:
        from weasyprint import HTML  # noqa: PLC0415 — необязательная зависимость (нужны Pango/GTK)
    except Exception:  # noqa: BLE001
        return HTMLResponse(html + "<script>window.print()</script>")
    pdf = HTML(string=html, base_url=str(request.base_url)).write_pdf()
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{obj.number}.pdf"'})


# --------------------------------------------------------------------------- черновики
@router.get("/drafts", response_class=HTMLResponse)
def drafts_page(request: Request, s: Session = Depends(get_session), user: User = Depends(require_editor)):
    stmt = select(ChangeSet)
    if not user.is_admin:
        stmt = stmt.where(ChangeSet.author_id == user.id)
    rows = list(s.scalars(stmt.where(ChangeSet.status.in_(("draft", "review"))).order_by(ChangeSet.id.desc())))
    closed = list(s.scalars(stmt.where(ChangeSet.status.in_(("accepted", "cancelled"))).order_by(
        ChangeSet.id.desc()).limit(30)))
    return render(request, "drafts.html", s, user, rows=rows, closed=closed)


def _visible_draft(s: Session, did: int, user: User) -> ChangeSet:
    d = s.get(ChangeSet, did)
    if d is None or not can_view_draft(user, d):
        return _404()
    return d


@router.get("/drafts/{did}", response_class=HTMLResponse)
def draft_page(did: int, request: Request, s: Session = Depends(get_session), user: User = Depends(require_editor)):
    d = _visible_draft(s, did, user)
    active = d.status in ("draft", "review")
    journal = list(s.scalars(select(AuditLog).where(AuditLog.draft_number == d.number).order_by(AuditLog.id)))
    return render(request, "draft.html", s, user, d=d, groups=review_groups(s, d) if active else [],
                  problems=validation.issues(s, d) if active else [], journal=journal)


@router.post("/drafts", dependencies=[Depends(check_csrf)])
def draft_start(request: Request, title: str = Form(""), s: Session = Depends(get_session),
                user: User = Depends(require_editor)):
    d = drafts.start(s, user, title or None)
    s.commit()
    request.session["draft_id"] = d.id
    return back(request)


@router.post("/drafts/{did}/open", dependencies=[Depends(check_csrf)])
def draft_open(did: int, request: Request, s: Session = Depends(get_session), user: User = Depends(require_editor)):
    d = _visible_draft(s, did, user)
    if d.status not in ("draft", "review"):
        raise HTTPException(400, "Черновик закрыт")
    request.session["draft_id"] = d.id
    from urllib.parse import urlencode
    focus = request.query_params.get("focus")
    query = urlencode({"focus": focus, "kind": request.query_params.get("kind", "")}) if focus else ""
    return RedirectResponse("/?" + query if query else "/", status_code=303)


@router.post("/drafts/leave", dependencies=[Depends(check_csrf)])
def draft_leave(request: Request):
    request.session.pop("draft_id", None)
    return RedirectResponse("/", status_code=303)


@router.post("/drafts/{did}/{action}", dependencies=[Depends(check_csrf)])
def draft_action(did: int, action: str, request: Request, comment: str = Form(""), s: Session = Depends(get_session),
                 user: User = Depends(require_editor)):
    d = _visible_draft(s, did, user)
    if action in ("submit", "accept") and d.status == ("draft" if action == "submit" else "review"):
        if action == "accept":
            require_admin(user)
        if validation.issues(s, d):
            request.session["draft_id"] = d.id
            return RedirectResponse("/?errors=1", status_code=303)
    try:
        if action == "submit":
            drafts.submit(s, d)
            msg = f"{d.number} отправлен на проверку"
        elif action == "accept":
            require_admin(user)
            n = drafts.accept(s, d, user)
            if comment.strip():
                d.comment = comment.strip()
            msg = f"{d.number} принят, изменено объектов: {n}"
        elif action == "return":
            drafts.return_to_work(s, d, user, comment)
            msg = f"{d.number} возвращён на доработку"
        elif action == "comment":
            require_admin(user)
            if d.status not in ("draft", "review") or not comment.strip():
                raise drafts.DraftError("Укажите комментарий для открытого черновика")
            d.comment = comment.strip()
            s.add(AuditLog(user_id=user.id, draft_number=d.number, object_uid="draft", text=d.comment))
            msg = "Комментарий сохранён"
        elif action == "cancel":
            drafts.cancel(s, d, user, comment or None)
            msg = f"{d.number} отменён"
        else:
            _404()
        s.commit()
        request.session["flash"] = msg
    except drafts.DraftError as e:
        s.rollback()
        request.session["flash"] = str(e)
        return back(request)
    if d.status in ("accepted", "cancelled") and request.session.get("draft_id") == d.id:
        request.session.pop("draft_id", None)
    return back(request)
