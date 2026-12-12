"""NetView — снимок сети (действующая версия или версия черновика) с удобными индексами.

Сеть небольшая (сотни линий), поэтому снимок загружается целиком на запрос.
"""
from __future__ import annotations

from collections import defaultdict
from functools import cached_property

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    CableMark, Cable, ColorScheme, ConnectorType, Cross, CrossType, LayType, Muff, MuffType, Node, Organization,
    Ownership, Pole, PoleType, Port, Segment, Splice,
)
from app.services import geometry
from app.services.drafts import resolve


class NetView:
    def __init__(self, s: Session, draft_id: int | None = None):
        self.s = s
        self.draft_id = draft_id
        self.poles: dict[str, Pole] = resolve(s, Pole, draft_id)
        self.nodes: dict[str, Node] = resolve(s, Node, draft_id)
        self.crosses: dict[str, Cross] = resolve(s, Cross, draft_id)
        self.muffs: dict[str, Muff] = resolve(s, Muff, draft_id)
        self.cables: dict[str, Cable] = resolve(s, Cable, draft_id)
        self.segments: dict[str, Segment] = resolve(s, Segment, draft_id)
        ports = resolve(s, Port, draft_id)
        splices = resolve(s, Splice, draft_id)
        owns = resolve(s, Ownership, draft_id)

        self.ports_by_cross: dict[str, list[Port]] = defaultdict(list)
        for p in ports.values():
            self.ports_by_cross[p.cross_uid].append(p)
        for lst in self.ports_by_cross.values():
            lst.sort(key=lambda p: p.n)
        self.splices_by_place: dict[str, list[Splice]] = defaultdict(list)
        for sp in splices.values():
            self.splices_by_place[sp.place_uid].append(sp)
        self.segs_by_cable: dict[str, list[Segment]] = defaultdict(list)
        self.segs_at_place: dict[str, list[Segment]] = defaultdict(list)
        for sg in self.segments.values():
            self.segs_by_cable[sg.cable_uid].append(sg)
            self.segs_at_place[sg.a_uid].append(sg)
            if sg.b_uid != sg.a_uid:
                self.segs_at_place[sg.b_uid].append(sg)
        for lst in self.segs_by_cable.values():
            lst.sort(key=lambda x: x.n)
        self.own_by_cable: dict[str, list[Ownership]] = defaultdict(list)
        for o in owns.values():
            self.own_by_cable[o.cable_uid].append(o)
        for lst in self.own_by_cable.values():
            lst.sort(key=lambda o: (not o.active, o.f_from))

    # ------------------------------------------------------------------ справочники
    @cached_property
    def marks(self) -> dict[int, CableMark]:
        return {m.id: m for m in self.s.scalars(select(CableMark))}

    @cached_property
    def schemes(self) -> dict[int, ColorScheme]:
        return {c.id: c for c in self.s.scalars(select(ColorScheme))}

    @cached_property
    def orgs(self) -> dict[int, Organization]:
        return {o.id: o for o in self.s.scalars(select(Organization))}

    @cached_property
    def lays(self) -> dict[int, LayType]:
        return {x.id: x for x in self.s.scalars(select(LayType))}

    @cached_property
    def connectors(self) -> dict[int, ConnectorType]:
        return {x.id: x for x in self.s.scalars(select(ConnectorType))}

    @cached_property
    def cross_types(self) -> dict[int, CrossType]:
        return {x.id: x for x in self.s.scalars(select(CrossType))}

    @cached_property
    def muff_types(self) -> dict[int, MuffType]:
        return {x.id: x for x in self.s.scalars(select(MuffType))}

    @cached_property
    def pole_types(self) -> dict[int, PoleType]:
        return {x.id: x for x in self.s.scalars(select(PoleType))}

    # ------------------------------------------------------------------ места и участки
    def is_muff(self, uid: str) -> bool:
        return uid in self.muffs

    def is_cross(self, uid: str) -> bool:
        return uid in self.crosses

    def place_number(self, uid: str) -> str:
        if uid in self.muffs:
            return self.muffs[uid].number
        if uid in self.crosses:
            return self.crosses[uid].number
        return "Конец не привязан"

    def place_label(self, uid: str) -> str:
        if uid in self.muffs:
            return f"Муфта {self.muffs[uid].number}"
        if uid in self.crosses:
            node = self.nodes[self.crosses[uid].node_uid]
            return node.name or node.address or node.number
        return "Конец не привязан"

    def cable_label(self, uid: str) -> str:
        segs = self.segs_by_cable.get(uid, [])
        if not segs:
            return self.cables[uid].number
        return f"{self.place_label(segs[0].a_uid)} — {self.place_label(segs[-1].b_uid)}"

    def place_xy(self, uid: str) -> list[float]:
        if uid in self.muffs:
            m = self.muffs[uid]
            return [m.lon, m.lat]
        c = self.crosses[uid]
        n = self.nodes[c.node_uid]
        return [n.lon, n.lat]

    def segs_at(self, place_uid: str) -> list[Segment]:
        segs = [s for s in self.segs_at_place.get(place_uid, []) if s.cable_uid in self.cables]
        return sorted(segs, key=lambda s: (self.cables[s.cable_uid].number, s.n))

    def seg_mark(self, seg: Segment) -> CableMark:
        return self.marks[seg.mark_id or self.cables[seg.cable_uid].mark_id]

    def seg_capacity(self, seg: Segment) -> int:
        return self.seg_mark(seg).capacity

    def seg_name(self, seg_uid: str) -> str:
        sg = self.segments.get(seg_uid)
        if sg is None:
            return "?"
        c = self.cables[sg.cable_uid]
        return f"{c.number} уч. {sg.n}" if len(self.segs_by_cable[c.uid]) > 1 else c.number

    def seg_length(self, seg: Segment) -> float:
        return geometry.length_m(seg.geom)

    def spans(self, seg: Segment) -> list[int]:
        """Тип прокладки (lay_id) каждого пролёта участка."""
        n = len(seg.geom) - 1
        sl = seg.span_lays
        return list(sl) if sl and len(sl) == n else [seg.lay_id] * n

    def span_runs(self, seg: Segment) -> list[tuple[int, int, int]]:
        """Подряд идущие пролёты одного типа: [(индекс первой вершины, индекс последней вершины, lay_id)]."""
        sp, runs = self.spans(seg), []
        for i, lay in enumerate(sp):
            if runs and runs[-1][2] == lay:
                runs[-1] = (runs[-1][0], i + 1, lay)
            else:
                runs.append((i, i + 1, lay))
        return runs

    def lay_lengths(self, seg: Segment) -> dict[int, float]:
        out: dict[int, float] = {}
        for i0, i1, lay in self.span_runs(seg):
            out[lay] = out.get(lay, 0.0) + geometry.length_m(seg.geom[i0:i1 + 1])
        return out

    def lay_label(self, seg: Segment, with_len: bool = False) -> str:
        parts = []
        for lay, m in self.lay_lengths(seg).items():
            name = self.lays[lay].name.lower()
            parts.append(f"{name} {round(m)} м" if with_len else name)
        return " + ".join(parts)

    def other_end(self, seg: Segment, place_uid: str) -> str:
        return seg.b_uid if seg.a_uid == place_uid else seg.a_uid

    def muff_entries(self, muff: Muff) -> int:
        """Число вводов муфты: заданное на муфте (добавленные вводы) или по типу."""
        return muff.entries or self.muff_types[muff.muff_type_id].entries

    def cross_capacity(self, cross_uid: str) -> int:
        return self.cross_types[self.crosses[cross_uid].cross_type_id].capacity

    def cross_connector(self, cross: Cross) -> str:
        cid = cross.connector_id or self.cross_types[cross.cross_type_id].default_connector_id
        return self.connectors[cid].label if cid else "—"

    def port_connector(self, cross: Cross, port: Port) -> str:
        return self.connectors[port.connector_id].label if port.connector_id else self.cross_connector(cross)

    def fibers_at_cross(self, cross_uid: str) -> int:
        return sum(self.seg_capacity(s) for s in self.segs_at(cross_uid))

    # ------------------------------------------------------------------ волокна
    def fiber(self, seg_uid: str, f: int) -> dict:
        sg = self.segments[seg_uid]
        mark = self.seg_mark(sg)
        mcols = self.schemes[mark.module_scheme_id].colors
        fcols = self.schemes[mark.fiber_scheme_id].colors
        m, i = (f - 1) // mark.per_module, (f - 1) % mark.per_module
        mc, fc = mcols[m % len(mcols)], fcols[i % len(fcols)]
        return {
            "module": m + 1, "module_name": mc["name"], "module_hex": mc["hex"],
            "name": fc["name"] + (" с меткой" if i >= len(fcols) else ""), "hex": fc["hex"],
            "owner": self.fiber_owner(sg.cable_uid, f),
        }

    def fiber_owner(self, cable_uid: str, f: int) -> str:
        for o in self.own_by_cable.get(cable_uid, []):
            if o.active and o.f_from <= f <= o.f_to:
                return self.orgs[o.org_id].name
        return self.orgs[self.cables[cable_uid].owner_id].name

    def splice_at(self, place_uid: str, seg_uid: str, f: int) -> Splice | None:
        for sp in self.splices_by_place.get(place_uid, []):
            if (sp.a_seg == seg_uid and sp.a_fiber == f) or (sp.b_seg == seg_uid and sp.b_fiber == f):
                return sp
        return None

    def port_at(self, cross_uid: str, seg_uid: str, f: int) -> Port | None:
        for p in self.ports_by_cross.get(cross_uid, []):
            if p.seg_uid == seg_uid and p.fiber == f:
                return p
        return None

    def far_endpoint(self, seg_uid: str, f: int, from_place: str) -> tuple[str, str, int]:
        seen = set()
        while (seg_uid, f, from_place) not in seen:
            seen.add((seg_uid, f, from_place))
            place = self.other_end(self.segments[seg_uid], from_place)
            sp = self.splice_at(place, seg_uid, f)
            if not sp:
                return place, seg_uid, f
            seg_uid, f = ((sp.b_seg, sp.b_fiber) if (sp.a_seg, sp.a_fiber) == (seg_uid, f)
                          else (sp.a_seg, sp.a_fiber))
            from_place = place
        return "", seg_uid, f

    def endpoint_caption(self, endpoint: tuple[str, str, int]) -> tuple[str, str]:
        place, seg_uid, f = endpoint
        if place in self.crosses:
            node = self.nodes[self.crosses[place].node_uid]
            port = self.port_at(place, seg_uid, f)
            suffix = f" · порт {port.n}" if port else " · не подключено"
            return (node.address or node.name or node.number) + suffix, node.uid
        if place in self.muffs:
            return f"Муфта {self.muffs[place].number} · лежит концом", place
        return "Конец не привязан или волокно замкнуто", ""

    def fiber_endpoints(self, seg_uid: str, f: int, place: str) -> tuple:
        far = self.far_endpoint(seg_uid, f, place)
        sp = self.splice_at(place, seg_uid, f)
        here = (place, seg_uid, f)
        if sp:
            other = (sp.b_seg, sp.b_fiber) if (sp.a_seg, sp.a_fiber) == (seg_uid, f) else (sp.a_seg, sp.a_fiber)
            here = self.far_endpoint(*other, place)
        return self.endpoint_caption(far), self.endpoint_caption(here)

    def far(self, seg_uid: str, f: int, from_place: str, depth: int = 0) -> str:
        """Куда приходит волокно, если идти по участку от from_place (через сварки муфт)."""
        p = self.other_end(self.segments[seg_uid], from_place)
        if p in self.crosses:
            port = self.port_at(p, seg_uid, f)
            return f"{self.place_number(p)} · порт {port.n}" if port else f"{self.place_number(p)} · не подключено"
        sp = self.splice_at(p, seg_uid, f)
        if sp is None or depth > 50:
            return f"{self.place_number(p)} · лежит концом"
        o_seg, o_f = (sp.b_seg, sp.b_fiber) if (sp.a_seg == seg_uid and sp.a_fiber == f) else (sp.a_seg, sp.a_fiber)
        return self.far(o_seg, o_f, p, depth + 1)

    def ends(self, seg_uid: str, f: int, place_uid: str) -> tuple[str, str]:
        """Конечные точки волокна, проходящего через place_uid: (по участку, через сварку/порт)."""
        if place_uid in self.crosses:
            port = self.port_at(place_uid, seg_uid, f)
            here = f"{self.place_number(place_uid)} · порт {port.n}" if port else f"{self.place_number(place_uid)} · не подключено"
        else:
            sp = self.splice_at(place_uid, seg_uid, f)
            if sp:
                o_seg, o_f = (sp.b_seg, sp.b_fiber) if (sp.a_seg == seg_uid and sp.a_fiber == f) else (sp.a_seg, sp.a_fiber)
                here = self.far(o_seg, o_f, place_uid)
            else:
                here = f"{self.place_number(place_uid)} · лежит концом"
        return self.far(seg_uid, f, place_uid), here
