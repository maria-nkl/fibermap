"""Проверки, блокирующие отправку и приёмку черновика."""
from app.models import Cable, Cross, Muff, Segment
from app.services.drafts import DraftError, changed_rows
from app.services.geometry import dist_m
from app.services.view import NetView


def issues(s, draft) -> list[str]:
    v = NetView(s, draft.id)
    previous = NetView(s)
    rows = changed_rows(s, draft)
    cable_ids = {row.uid for row in rows if isinstance(row, Cable)}
    cable_ids.update(row.cable_uid for row in rows if isinstance(row, Segment))
    places = {row.uid for row in rows if isinstance(row, (Cross, Muff))}
    errors = []
    for uid in sorted(cable_ids):
        cable = v.cables.get(uid)
        if not cable or cable.status == "decommissioned":
            continue
        for sg in v.segs_by_cable[uid]:
            label = f"{cable.number}, участок {sg.n}"
            for end, point, side in ((sg.a_uid, sg.geom[0], "начало"), (sg.b_uid, sg.geom[-1], "конец")):
                places.add(end)
                if end not in v.crosses and end not in v.muffs:
                    ending = "привязано" if side == "начало" else "привязан"
                    errors.append(f"{label}: {side} не {ending} к муфте или зданию.")
                elif dist_m(point, v.place_xy(end)) > 2:
                    errors.append(f"{label}: {side} не совпадает с координатами объекта.")
            old = previous.segments.get(sg.uid)
            codes = {v.lays[lid].code for lid in v.spans(sg)}
            mark = v.seg_mark(sg)
            invalid = codes - set(mark.allowed_lay) if mark.allowed_lay else set()
            if old and previous.seg_mark(old).id == mark.id:
                invalid -= {previous.lays[lid].code for lid in previous.spans(old)}
            if invalid:
                names = ", ".join(sorted(lay.name for lay in v.lays.values() if lay.code in invalid))
                errors.append(f"{label}: марка «{mark.name}» не допускает прокладку «{names}».")
    for uid in sorted(places):
        if uid in v.muffs:
            number = v.muffs[uid].number
            if any(m.uid != uid and m.number.casefold() == number.casefold() for m in v.muffs.values()):
                errors.append(f"Обозначение муфты {number} повторяется.")
        if uid in v.crosses:
            used, cap = v.fibers_at_cross(uid), v.cross_capacity(uid)
            if used > cap:
                errors.append(f"{v.crosses[uid].number}: заведено {used} волокон при ёмкости {cap}.")
    return sorted(set(errors))


def ensure_ready(s, draft) -> None:
    errors = issues(s, draft)
    if errors:
        raise DraftError("Устраните ошибки черновика:\n" + "\n".join(errors))
