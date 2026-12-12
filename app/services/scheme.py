"""Схема разварки муфты / кросса в SVG. Один и тот же рендер для экрана и PDF.

Цвета задаются CSS-переменными (--ink, --muted, --soft, --panel, --acc, --acc-soft): страница и PDF
определяют их сами.
"""
from __future__ import annotations

import json
from html import escape

from app.services.view import NetView

RH, HH, GB = 27, 48, 16
DARK_TEXT_ON = {"#ffffff", "#f2d21b", "#f08fb4", "#8e959c", "#19b5b0", "#f08a1c"}


def _a(v) -> str:
    return escape(str(v), quote=True)


def _tip(title: str, lines: list[str], ends: str | None) -> str:
    return _a(json.dumps({"t": title, "l": lines, "e": ends}, ensure_ascii=False))


def render(v: NetView, place_uid: str, width: int = 680, interactive: bool = True) -> str:
    kind = "muff" if v.is_muff(place_uid) else "cross"
    segs = [sg.uid for sg in v.segs_at(place_uid)]
    if kind == "muff":
        # проходящий кабель: входящий участок слева, остальные справа
        incoming = [u for u in segs if v.segments[u].b_uid == place_uid]
        left = incoming[:1] or segs[:1]
        right = [u for u in segs if u not in left]
        conns = [(sp.uid, f"{sp.a_seg}:{sp.a_fiber}", f"{sp.b_seg}:{sp.b_fiber}", (sp.a_seg, sp.a_fiber))
                 for sp in v.splices_by_place.get(place_uid, [])]
    else:
        left, right = segs, ["PORTS"]
        conns = [(p.uid, f"{p.seg_uid}:{p.fiber}", f"P:{p.n}", (p.seg_uid, p.fiber))
                 for p in v.ports_by_cross.get(place_uid, []) if p.seg_uid]
    busy = {c[1] for c in conns} | {c[2] for c in conns}

    W = width
    gap = min(204, max(80, int(W * 0.30)))
    bw = min(244, (W - gap - 8) // 2)
    xl, xr = 4, W - 4 - bw
    compact = bw < 200
    caption_width = 220
    ends: dict[str, tuple[float, float, str]] = {}
    rows: list[str] = []
    nubs: list[str] = []

    def nub(key: str, x: float, y: float, fill: str, free: bool) -> None:
        nubs.append(f'<circle cx="{x}" cy="{y}" r="4.5" fill="{fill}" stroke="var(--ink)" stroke-width="1.4" '
                    f'pointer-events="none"/>')
        if interactive:
            nubs.append(f'<circle class="end{" free" if free else ""}" data-end="{_a(key)}" cx="{x}" cy="{y}" '
                        f'r="10" fill="transparent"/>')

    def header(x: int, y: int, side: str, t1: str, t1b: str, t2: str) -> None:
        tx, an = (x + 12, "start") if side == "L" else (x + bw - 12, "end")
        rows.append(f'<rect x="{x}" y="{y}" width="{bw}" height="{HH - 6}" rx="8" fill="var(--soft)"/>'
                    f'<text x="{tx}" y="{y + 18}" font-size="14" font-weight="700" fill="var(--ink)" '
                    f'text-anchor="{an}">{escape(t1)} <tspan font-weight="400" fill="var(--muted)">{escape(t1b)}'
                    f'</tspan></text><text x="{tx}" y="{y + 35}" font-size="12" fill="var(--muted)" '
                    f'text-anchor="{an}">{escape(t2)}</text>')

    def caption(x: int, y: float, side: str, endpoints) -> None:
        anchor, tx = ("end", x - 8) if side == "L" else ("start", x + bw + 8)
        pair = endpoints if side == "L" else endpoints[::-1]
        for j, (name, uid) in enumerate(pair):
            text = name if len(name) <= 32 else name[:31] + "…"
            label = (f'<text x="{tx}" y="{y - 2 + 12 * j}" text-anchor="{anchor}" font-size="12" '
                     f'fill="var(--{"acc" if interactive and uid else "muted"})"><title>{escape(name)}</title>'
                     f'{["←", "→"][j]} {escape(text)}</text>')
            if interactive and uid:
                label = f'<a href="/?focus={_a(uid)}" data-focus="{_a(uid)}" aria-label="{_a(name)}">{label}</a>'
            rows.append(label)

    def ports_block(x: int, y: int, side: str) -> int:
        c = v.crosses[place_uid]
        ct = v.cross_types[c.cross_type_id]
        header(x, y, side, f"Порты {c.number}", "", f"{ct.name} · {v.cross_connector(c)}")
        y += HH
        inner = x if side == "R" else x + bw
        for p in v.ports_by_cross.get(place_uid, []):
            key, cy = f"P:{p.n}", y + RH / 2
            free = key not in busy
            ends[key] = (inner, cy, side)
            conn = v.port_connector(c, p)
            if p.seg_uid:
                fi = v.fiber(p.seg_uid, p.fiber)
                caption(x, cy, side, v.fiber_endpoints(p.seg_uid, p.fiber, place_uid))
                tip = _tip(f"Порт {p.n} · {conn}", [f"{v.seg_name(p.seg_uid)}, волокно {p.fiber} ({fi['name']})",
                                                     f"Владелец: {fi['owner']}"],
                           "Дальний конец: " + v.far(p.seg_uid, p.fiber, place_uid))
            else:
                tip = _tip(f"Порт {p.n} · {conn}", ["Свободен"], None)
            over = p.connector_id is not None
            rows.append(f'<g class="row" data-key="{key}" data-tip="{tip}"><rect class="bg" fill="transparent" x="{x}" y="{y}" '
                        f'width="{bw}" height="{RH}" rx="4"/><text x="{x + 16}" y="{cy + 4.5}" font-size="13" '
                        f'fill="var(--ink)">порт {p.n}</text><text x="{x + bw - 10}" y="{cy + 4.5}" font-size="12" '
                        f'text-anchor="end" fill="{"var(--acc)" if over else "var(--muted)"}" '
                        f'font-weight="{700 if over else 400}">{escape(conn)}</text></g>')
            nub(key, inner, cy, "var(--panel)" if free else "var(--ink)", free)
            y += RH
        return y + GB

    def seg_block(sid: str, x: int, y: int, side: str) -> int:
        sg = v.segments[sid]
        mark = v.seg_mark(sg)
        lay = v.lay_label(sg)
        title = v.cable_label(sg.cable_uid) if kind == "cross" else v.seg_name(sid)
        header(x, y, side, title, "",
               mark.name + ("" if compact else f" · {lay}"))
        y += HH
        y0 = y
        inner = x + bw if side == "L" else x
        an = "start" if side == "L" else "end"
        mcols = v.schemes[mark.module_scheme_id].colors
        for m in range(mark.modules):
            mc = mcols[m % len(mcols)]["hex"]
            sx = x if side == "L" else x + bw - 16
            tc = "#111" if mc.lower() in DARK_TEXT_ON else "#fff"
            rows.append(f'<rect x="{sx}" y="{y0 + m * mark.per_module * RH + 1}" width="16" '
                        f'height="{mark.per_module * RH - 2}" rx="3" fill="{mc}" stroke="rgba(0,0,0,.25)"/>'
                        f'<text x="{sx + 8}" y="{y0 + m * mark.per_module * RH + 14}" font-size="10" '
                        f'font-weight="700" text-anchor="middle" fill="{tc}">{m + 1}</text>')
        for f in range(1, mark.capacity + 1):
            fi = v.fiber(sid, f)
            key, cy = f"{sid}:{f}", y + RH / 2
            free = key not in busy
            ends[key] = (inner, cy, side)
            nx = x + 22 if side == "L" else x + bw - 22
            dx = x + 52 if side == "L" else x + bw - 52
            tx = x + 63 if side == "L" else x + bw - 63
            lx = inner - 12 if side == "L" else inner + 12
            endpoints = v.fiber_endpoints(sid, f, place_uid)
            caption(x, cy, side, endpoints)
            e1, e2 = (text for text, _ in endpoints)
            tip = _tip(f"{v.seg_name(sid)} · волокно {f}",
                       [f"Модуль {fi['module']} ({fi['module_name']}), волокно {fi['name']}",
                        f"Владелец: {fi['owner']}"], f"{e1} ⟷ {e2}")
            bgx = x + 16 if side == "L" else x
            name = "" if compact else (f'<text x="{tx}" y="{cy + 4.5}" font-size="12.5" fill="var(--muted)" '
                                       f'text-anchor="{an}">{escape(fi["name"])}</text>')
            loose = "" if (not free or compact) else (
                f'<text x="{lx}" y="{cy + 4}" font-size="11.5" font-style="italic" fill="var(--muted)" '
                f'text-anchor="{"end" if side == "L" else "start"}">лежит концом</text>')
            rows.append(f'<g class="row" data-key="{key}" data-tip="{tip}"><rect class="bg" fill="transparent" x="{bgx}" y="{y}" '
                        f'width="{bw - 16}" height="{RH}" rx="4"/><text x="{nx}" y="{cy + 4.5}" font-size="13" '
                        f'font-weight="600" fill="var(--ink)" text-anchor="{an}">{f}</text>'
                        f'<circle cx="{dx}" cy="{cy}" r="5.5" fill="{fi["hex"]}" stroke="rgba(0,0,0,.45)"/>'
                        f'{name}{loose}</g>')
            nub(key, inner, cy, "var(--panel)" if free else fi["hex"], free)
            y += RH
        return y + GB

    yl = yr = 4
    for sid in left:
        yl = seg_block(sid, xl, yl, "L")
    for sid in right:
        yr = ports_block(xr, yr, "R") if sid == "PORTS" else seg_block(sid, xr, yr, "R")
    H = max(yl, yr, 60)

    # Ортогональная трассировка, как в паспортах: горизонталь → вертикаль в своей «дорожке» → горизонталь.
    # Каждому соединению со сдвигом по высоте выделяется отдельная дорожка, чтобы вертикали не сливались.
    gap_l, gap_r = xl + bw + 16, xr - 16
    placed = [(c, ends[c[1]], ends[c[2]]) for c in conns if c[1] in ends and c[2] in ends]
    cross_side, same_side, straight = [], [], []
    for c, a, b in placed:
        if a[2] == b[2]:
            same_side.append((c, a, b))
        elif abs(a[1] - b[1]) < 0.5:
            straight.append((c, a, b))
        else:
            left_end, right_end = (a, b) if a[2] == "L" else (b, a)
            cross_side.append((c, left_end, right_end))
    # идущие вниз — дорожки слева направо от нижних к верхним; идущие вверх — от верхних к нижним
    down = sorted((x for x in cross_side if x[2][1] > x[1][1]), key=lambda x: -x[1][1])
    up = sorted((x for x in cross_side if x[2][1] < x[1][1]), key=lambda x: x[1][1])
    order = down + up
    span = max(gap_r - gap_l, 20)
    step = min(10.0, span / (len(order) + 1)) if order else 0
    x0 = (gap_l + gap_r) / 2 - step * (len(order) - 1) / 2
    routes: dict[str, str] = {}
    for i, (c, a, b) in enumerate(order):
        lx = round(x0 + i * step, 1)
        routes[c[0]] = f"M{a[0]} {a[1]}H{lx}V{b[1]}H{b[0]}"
    for c, a, b in straight:
        routes[c[0]] = f"M{a[0]} {a[1]}H{b[0]}"
    # оба конца с одной стороны (отвод в разветвительной муфте): петля в свою дорожку у края блока
    for j, (c, a, b) in enumerate(sorted(same_side, key=lambda x: abs(x[1][1] - x[2][1]))):
        off = 14 + j * min(8.0, span / 2 / (len(same_side) + 1))
        lx = round(a[0] + off if a[2] == "L" else a[0] - off, 1)
        routes[c[0]] = f"M{a[0]} {a[1]}H{lx}V{b[1]}H{b[0]}"

    cs = []
    for cid, k1, k2, (fs, ff) in conns:
        if cid not in routes:
            continue
        d = routes[cid]
        col = v.fiber(fs, ff)["hex"]
        hit = f'<path d="{d}" fill="none" stroke="transparent" stroke-width="12"/>' if interactive else ""
        cs.append(f'<g class="conn" data-c="{cid}" data-k1="{_a(k1)}" data-k2="{_a(k2)}" stroke-linejoin="miter">'
                  f'<path class="o" d="{d}" fill="none" stroke="var(--ink)" stroke-width="4.2"/>'
                  f'<path d="{d}" fill="none" stroke="{col}" stroke-width="2.4"/>{hit}</g>')

    tmp = '<path class="tmp" fill="none" stroke="var(--acc)" stroke-width="2.5" stroke-dasharray="6 4" d=""/>' \
        if interactive else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{-caption_width} 0 {W + 2 * caption_width} {H}" width="100%" '
            f'font-family="Schibsted Grotesk, Arial, sans-serif" data-kind="{kind}" data-place="{place_uid}">'
            f'<g>{"".join(rows)}</g><g>{"".join(cs)}</g><g>{"".join(nubs)}</g>{tmp}</svg>')
