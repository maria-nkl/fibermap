"""Черновики: копирование при записи, блокировки, принятие, нумерация, журнал."""
from __future__ import annotations

import copy
from datetime import datetime

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import (
    VERSIONED_MODELS, AuditLog, Cable, ChangeSet, Counter, Cross, Muff, Node, Ownership, Pole, Port, Segment,
    Splice, User, new_uid,
)


class DraftError(Exception):
    status_code = 400


class LockedError(DraftError):
    status_code = 409


class NotFound(DraftError):
    status_code = 404


# --------------------------------------------------------------------------- нумерация
PREFIX = {Pole: "ОП", Node: "У", Cross: "К", Muff: "М", Cable: "Л"}


def next_number(s: Session, prefix: str) -> str:
    c = s.get(Counter, prefix)
    if c is None:
        c = Counter(prefix=prefix, value=0)
        s.add(c)
    c.value += 1
    s.flush()
    return f"{prefix}-{c.value:04d}"


# --------------------------------------------------------------------------- чтение
def resolve(s: Session, model: type, draft_id: int | None = None, include_deleted: bool = False) -> dict:
    """Записи модели в виде {uid: запись}: действующие + (если задан) переопределённые черновиком."""
    cond = model.draft_id.is_(None) if draft_id is None else or_(model.draft_id.is_(None), model.draft_id == draft_id)
    out: dict = {}
    for r in s.scalars(select(model).where(cond)):
        cur = out.get(r.uid)
        if cur is None or r.draft_id is not None:
            out[r.uid] = r
    if not include_deleted:
        out = {k: v for k, v in out.items() if not v.is_deleted}
    return out


def get(s: Session, model: type, uid: str, draft_id: int | None = None):
    q = select(model).where(model.uid == uid)
    q = q.where(model.draft_id.is_(None)) if draft_id is None else q.where(or_(model.draft_id.is_(None), model.draft_id == draft_id))
    rows = list(s.scalars(q))
    row = next((r for r in rows if r.draft_id is not None), rows[0] if rows else None)
    if row is None or row.is_deleted:
        raise NotFound("Объект не найден")
    return row


# --------------------------------------------------------------------------- блокировки
LOCK_ROOT = {Segment: "cable_uid", Ownership: "cable_uid", Port: "cross_uid", Splice: "place_uid"}


def lock_key(obj) -> str:
    attr = LOCK_ROOT.get(type(obj))
    return getattr(obj, attr) if attr else obj.uid


def lock_owner(s: Session, uid: str) -> ChangeSet | None:
    from app.models import Lock
    lk = s.scalar(select(Lock).where(Lock.object_uid == uid))
    return s.get(ChangeSet, lk.draft_id) if lk else None


def acquire(s: Session, draft: ChangeSet, key: str) -> None:
    from app.models import Lock
    lk = s.scalar(select(Lock).where(Lock.object_uid == key))
    if lk and lk.draft_id != draft.id:
        other = s.get(ChangeSet, lk.draft_id)
        raise LockedError(f"Объект уже в черновике {other.number} (автор: {other.author.full_name}). "
                          f"Откройте этот черновик или попросите администратора снять блокировку.")
    if not lk:
        s.add(Lock(object_uid=key, draft_id=draft.id))
        s.flush()


def _ensure_editable(s: Session, draft: ChangeSet) -> None:
    if draft.status != "draft" and not (
        draft.status == "review" and s.info.get("review_draft_id") == draft.id
    ):
        raise DraftError(f"Черновик {draft.number} в статусе «{draft.status_label}» — правка закрыта")


# --------------------------------------------------------------------------- запись
_SKIP = {"id", "draft_id"}


def writable(s: Session, draft: ChangeSet, obj):
    """Возвращает копию объекта в черновике (создаёт при первой правке) и ставит блокировку."""
    _ensure_editable(s, draft)
    acquire(s, draft, lock_key(obj))
    if obj.draft_id == draft.id:
        obj.version += 1
        return obj
    if obj.draft_id is not None:
        raise DraftError("Объект принадлежит другому черновику")
    cols = {c.key: copy.deepcopy(getattr(obj, c.key)) for c in obj.__table__.columns if c.key not in _SKIP}
    cp = type(obj)(**cols)
    cp.draft_id = draft.id
    cp.version = obj.version + 1
    s.add(cp)
    s.flush()
    return cp


def create(s: Session, draft: ChangeSet, model: type, **fields):
    _ensure_editable(s, draft)
    if model in PREFIX and "number" not in fields:
        number = next_number(s, PREFIX[model])
        while model is Muff and s.scalar(select(Muff.id).where(Muff.number == number).limit(1)) is not None:
            number = next_number(s, PREFIX[model])
        fields["number"] = number
    obj = model(uid=new_uid(), draft_id=draft.id, **fields)
    acquire(s, draft, lock_key(obj))
    s.add(obj)
    s.flush()
    return obj


def remove(s: Session, draft: ChangeSet, obj) -> None:
    cp = writable(s, draft, obj)
    cp.is_deleted = True


def check_version(obj, version: int | None) -> None:
    if version is not None and obj.version != version:
        raise LockedError("Данные изменил другой пользователь. Обновите карточку и повторите.")


# --------------------------------------------------------------------------- жизненный цикл
def start(s: Session, user: User, title: str | None = None) -> ChangeSet:
    if not user.can_edit:
        raise DraftError("Недостаточно прав")
    d = ChangeSet(number=next_number(s, "Ч"), title=title, status="draft", author_id=user.id)
    s.add(d)
    s.flush()
    return d


def submit(s: Session, draft: ChangeSet) -> None:
    _ensure_editable(s, draft)
    if not changed_rows(s, draft):
        raise DraftError("В черновике нет изменений")
    from app.services.validation import ensure_ready
    ensure_ready(s, draft)
    draft.status = "review"
    draft.submitted_at = datetime.now()


def return_to_work(s: Session, draft: ChangeSet, admin: User, comment: str) -> None:
    if not admin.is_admin:
        raise DraftError("Возвращать на доработку может только администратор")
    if draft.status != "review":
        raise DraftError("Черновик не на проверке")
    if not comment.strip():
        raise DraftError("Укажите комментарий")
    draft.status = "draft"
    draft.comment = comment.strip()


def cancel(s: Session, draft: ChangeSet, user: User, reason: str | None = None) -> None:
    """Отмена черновика (автором/редактором) или принудительное снятие блокировки администратором."""
    from app.models import Lock
    if draft.status in ("accepted", "cancelled"):
        raise DraftError("Черновик уже закрыт")
    if draft.status == "review" and not user.is_admin:
        raise DraftError("Черновик на проверке — отменить может администратор")
    keys = [lk.object_uid for lk in s.scalars(select(Lock).where(Lock.draft_id == draft.id))]
    for m in VERSIONED_MODELS:
        for r in s.scalars(select(m).where(m.draft_id == draft.id)):
            s.delete(r)
    for lk in s.scalars(select(Lock).where(Lock.draft_id == draft.id)):
        s.delete(lk)
    draft.status = "cancelled"
    draft.decided_at = datetime.now()
    draft.decided_by_id = user.id
    draft.comment = reason or draft.comment
    if reason:
        for k in keys:
            s.add(AuditLog(user_id=user.id, draft_number=draft.number, object_uid=k,
                           text=f"Блокировка снята, черновик {draft.number} отменён. Причина: {reason}"))


def changed_rows(s: Session, draft: ChangeSet) -> list:
    out = []
    for m in VERSIONED_MODELS:
        out.extend(s.scalars(select(m).where(m.draft_id == draft.id)))
    return out


def accept(s: Session, draft: ChangeSet, admin: User) -> int:
    """Применяет черновик в одной транзакции. Возвращает число изменённых объектов."""
    from app.models import Lock
    if not admin.is_admin:
        raise DraftError("Принимать черновики может только администратор")
    if draft.status != "review":
        raise DraftError("Принять можно только черновик на проверке")
    from app.services.validation import ensure_ready
    ensure_ready(s, draft)
    from app.services.describe import diff_entries
    entries = diff_entries(s, draft)
    n = 0
    for m in VERSIONED_MODELS:
        for d in list(s.scalars(select(m).where(m.draft_id == draft.id))):
            prod = s.scalar(select(m).where(m.uid == d.uid, m.draft_id.is_(None)))
            if prod is not None:
                for c in d.__table__.columns:
                    if c.key not in _SKIP | {"version", "uid"}:
                        setattr(prod, c.key, getattr(d, c.key))
                prod.version += 1
                s.delete(d)
                target = prod
            else:
                d.draft_id = None
                target = d
            if isinstance(target, Cable) and target.status == "draft":
                target.status = "work"
            n += 1
    s.flush()
    for root, text in entries:
        s.add(AuditLog(user_id=draft.author_id, draft_number=draft.number, object_uid=root, text=text))
    for lk in s.scalars(select(Lock).where(Lock.draft_id == draft.id)):
        s.delete(lk)
    draft.status = "accepted"
    draft.decided_at = datetime.now()
    draft.decided_by_id = admin.id
    return n
