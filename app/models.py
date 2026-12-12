"""Модель данных.

Справочники — обычные таблицы с мягким удалением.

Объекты сети — «версионные» (см. VersionedMixin): у каждой записи есть логический
uid. Действующая версия имеет draft_id = NULL; черновик хранит копию изменённой
записи с тем же uid и своим draft_id (копирование при записи). Объекты ссылаются
друг на друга по uid, поэтому копия в черновике и действующая запись
взаимозаменяемы. При принятии черновика копии заменяют действующие записи.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import JSON, Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def new_uid() -> str:
    return uuid.uuid4().hex


class SoftDeleteMixin:
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


# --------------------------------------------------------------------------- справочники
class Organization(SoftDeleteMixin, Base):
    __tablename__ = "organization"
    owns_cables: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    owns_poles: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    short_name: Mapped[str | None] = mapped_column(String(60))
    inn: Mapped[str | None] = mapped_column(String(12))
    contacts: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)

    def __str__(self) -> str:
        return self.name


class ColorScheme(SoftDeleteMixin, Base):
    """Схема цветовой маркировки. colors: [{"name": "синий", "hex": "#1f5fd1", "mark": false}, ...]"""
    __tablename__ = "color_scheme"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    colors: Mapped[list] = mapped_column(JSON, default=list)

    def __str__(self) -> str:
        return self.name


class FiberType(SoftDeleteMixin, Base):
    __tablename__ = "fiber_type"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40))
    mode: Mapped[str] = mapped_column(String(2), default="SM")  # SM | MM

    def __str__(self) -> str:
        return self.code


class CableMark(SoftDeleteMixin, Base):
    __tablename__ = "cable_mark"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    manufacturer: Mapped[str | None] = mapped_column(String(120))
    fiber_type_id: Mapped[int | None] = mapped_column(ForeignKey("fiber_type.id"))
    modules: Mapped[int] = mapped_column(Integer, default=1)
    per_module: Mapped[int] = mapped_column(Integer, default=8)
    module_scheme_id: Mapped[int] = mapped_column(ForeignKey("color_scheme.id"))
    fiber_scheme_id: Mapped[int] = mapped_column(ForeignKey("color_scheme.id"))
    allowed_lay: Mapped[list | None] = mapped_column(JSON)  # коды типов прокладки
    diameter_mm: Mapped[float | None] = mapped_column(Float)
    tensile_kn: Mapped[float | None] = mapped_column(Float)
    note: Mapped[str | None] = mapped_column(Text)

    fiber_type: Mapped[FiberType | None] = relationship()
    module_scheme: Mapped[ColorScheme] = relationship(foreign_keys=[module_scheme_id])
    fiber_scheme: Mapped[ColorScheme] = relationship(foreign_keys=[fiber_scheme_id])

    @property
    def capacity(self) -> int:
        return self.modules * self.per_module

    def __str__(self) -> str:
        return self.name


class ConnectorType(SoftDeleteMixin, Base):
    __tablename__ = "connector_type"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(20))  # SC, LC, FC, ST, E2000
    polish: Mapped[str] = mapped_column(String(10), default="UPC")  # UPC | APC

    @property
    def label(self) -> str:
        return f"{self.name}/{self.polish}"

    def __str__(self) -> str:
        return self.label


class MuffType(SoftDeleteMixin, Base):
    __tablename__ = "muff_type"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    manufacturer: Mapped[str | None] = mapped_column(String(120))
    entries: Mapped[int] = mapped_column(Integer, default=4)
    max_splices: Mapped[int] = mapped_column(Integer, default=96)
    purpose: Mapped[str] = mapped_column(String(40), default="проходная")

    def __str__(self) -> str:
        return self.name


class CrossType(SoftDeleteMixin, Base):
    __tablename__ = "cross_type"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    capacity: Mapped[int] = mapped_column(Integer)  # 8/16/24/48/96
    mounting: Mapped[str] = mapped_column(String(40), default="настенный")
    default_connector_id: Mapped[int | None] = mapped_column(ForeignKey("connector_type.id"))

    default_connector: Mapped[ConnectorType | None] = relationship()

    def __str__(self) -> str:
        return f"{self.name} ({self.capacity})"


class PoleType(SoftDeleteMixin, Base):
    __tablename__ = "pole_type"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    material: Mapped[str | None] = mapped_column(String(40))
    purpose: Mapped[str | None] = mapped_column(String(80))

    def __str__(self) -> str:
        return self.name


class LayType(SoftDeleteMixin, Base):
    """Тип прокладки и стиль линии на карте."""
    __tablename__ = "lay_type"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)  # air | ground | wall
    name: Mapped[str] = mapped_column(String(60))
    color: Mapped[str] = mapped_column(String(9), default="#1f2328")
    weight: Mapped[float] = mapped_column(Float, default=3.0)
    dash: Mapped[str | None] = mapped_column(String(30))  # "7 5"

    def __str__(self) -> str:
        return self.name


ROLES = {"viewer": "Просмотр", "editor": "Редактор", "admin": "Администратор"}


class User(SoftDeleteMixin, Base):
    __tablename__ = "user"
    id: Mapped[int] = mapped_column(primary_key=True)
    login: Mapped[str] = mapped_column(String(60), unique=True)
    full_name: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(10), default="viewer")
    org_id: Mapped[int | None] = mapped_column(ForeignKey("organization.id"))
    password_hash: Mapped[str] = mapped_column(String(255), default="")
    is_blocked: Mapped[bool] = mapped_column(Boolean, default=False)

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def can_edit(self) -> bool:
        return self.role in ("editor", "admin")

    def __str__(self) -> str:
        return self.full_name


class Counter(Base):
    """Счётчики автоматической нумерации по префиксам (Л, М, К, ОП, У, Ч)."""
    __tablename__ = "counter"
    prefix: Mapped[str] = mapped_column(String(4), primary_key=True)
    value: Mapped[int] = mapped_column(Integer, default=0)


# --------------------------------------------------------------------------- черновики
DRAFT_STATUSES = {"draft": "Черновик", "review": "На проверке", "accepted": "Принят", "cancelled": "Отменён"}


class ChangeSet(Base):
    __tablename__ = "change_set"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(12), unique=True)
    title: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(10), default="draft")
    author_id: Mapped[int] = mapped_column(ForeignKey("user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, server_default=func.now())  # местное время
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime)
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    comment: Mapped[str | None] = mapped_column(Text)

    author: Mapped[User] = relationship(foreign_keys=[author_id])
    decided_by: Mapped[User | None] = relationship(foreign_keys=[decided_by_id])

    @property
    def status_label(self) -> str:
        return DRAFT_STATUSES.get(self.status, self.status)


class Lock(Base):
    """Блокировка: линия/муфта/кросс/опора/узел входит не более чем в один черновик."""
    __tablename__ = "lock"
    id: Mapped[int] = mapped_column(primary_key=True)
    object_uid: Mapped[str] = mapped_column(String(32), unique=True)
    draft_id: Mapped[int] = mapped_column(ForeignKey("change_set.id", ondelete="CASCADE"), index=True)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, server_default=func.now())  # местное время
    user_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    draft_number: Mapped[str | None] = mapped_column(String(12))
    object_uid: Mapped[str] = mapped_column(String(32), index=True)
    text: Mapped[str] = mapped_column(Text)

    user: Mapped[User | None] = relationship()


# --------------------------------------------------------------------------- объекты сети
class VersionedMixin:
    id: Mapped[int] = mapped_column(primary_key=True)
    uid: Mapped[str] = mapped_column(String(32), index=True, default=new_uid)
    draft_id: Mapped[int | None] = mapped_column(ForeignKey("change_set.id", ondelete="CASCADE"), index=True)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class Pole(VersionedMixin, Base):
    __tablename__ = "pole"
    number: Mapped[str] = mapped_column(String(12), index=True)
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
    pole_type_id: Mapped[int | None] = mapped_column(ForeignKey("pole_type.id"))
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("organization.id"))
    marking: Mapped[str | None] = mapped_column(String(60))
    note: Mapped[str | None] = mapped_column(Text)


class Node(VersionedMixin, Base):
    """Узел: здание / контейнер / уличный шкаф, где стоят кроссы."""
    __tablename__ = "node"
    number: Mapped[str] = mapped_column(String(12), index=True)
    name: Mapped[str | None] = mapped_column(String(200))
    address: Mapped[str | None] = mapped_column(String(300))
    kind: Mapped[str] = mapped_column(String(20), default="здание")
    access: Mapped[str | None] = mapped_column(Text)
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)


class Cross(VersionedMixin, Base):
    __tablename__ = "cross"
    number: Mapped[str] = mapped_column(String(12), index=True)
    name: Mapped[str | None] = mapped_column(String(200))
    node_uid: Mapped[str] = mapped_column(String(32), index=True)
    cross_type_id: Mapped[int] = mapped_column(ForeignKey("cross_type.id"))
    connector_id: Mapped[int | None] = mapped_column(ForeignKey("connector_type.id"))
    internal_lengths: Mapped[dict | None] = mapped_column(JSON)  # {seg_uid: метры внутри здания}
    room: Mapped[str | None] = mapped_column(String(120))  # помещение в здании: «Аппаратная», «Подвал»
    location: Mapped[str | None] = mapped_column(String(300))  # место в помещении: стойка, юнит, шкаф


class Port(VersionedMixin, Base):
    __tablename__ = "port"
    cross_uid: Mapped[str] = mapped_column(String(32), index=True)
    n: Mapped[int] = mapped_column(Integer)
    connector_id: Mapped[int | None] = mapped_column(ForeignKey("connector_type.id"))  # NULL = как у кросса
    seg_uid: Mapped[str | None] = mapped_column(String(32))
    fiber: Mapped[int | None] = mapped_column(Integer)


class Muff(VersionedMixin, Base):
    __tablename__ = "muff"
    number: Mapped[str] = mapped_column(String(12), index=True)
    name: Mapped[str | None] = mapped_column(String(200))
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
    muff_type_id: Mapped[int] = mapped_column(ForeignKey("muff_type.id"))
    entries: Mapped[int | None] = mapped_column(Integer)  # фактическое число вводов; NULL — как у типа муфты
    pole_uid: Mapped[str | None] = mapped_column(String(32), index=True)
    mounted_on: Mapped[date | None] = mapped_column(Date)
    reserves: Mapped[dict | None] = mapped_column(JSON)  # {seg_uid: метры запаса}


CABLE_STATUSES = {"draft": "Черновик", "work": "В работе", "decommissioned": "Выведен из эксплуатации"}


class Cable(VersionedMixin, Base):
    """Линия = кабель, оконеченный кроссами (или муфтой для отвода)."""
    __tablename__ = "cable"
    number: Mapped[str] = mapped_column(String(12), index=True)
    name: Mapped[str | None] = mapped_column(String(200))
    mark_id: Mapped[int] = mapped_column(ForeignKey("cable_mark.id"))
    owner_id: Mapped[int] = mapped_column(ForeignKey("organization.id"))
    status: Mapped[str] = mapped_column(String(16), default="draft")
    year: Mapped[int | None] = mapped_column(Integer)
    project_no: Mapped[str | None] = mapped_column(String(60))
    note: Mapped[str | None] = mapped_column(Text)


class Segment(VersionedMixin, Base):
    """Участок кабеля между двумя точками разрыва (муфта/кросс). geom: [[lon, lat], ...]"""
    __tablename__ = "segment"
    cable_uid: Mapped[str] = mapped_column(String(32), index=True)
    n: Mapped[int] = mapped_column(Integer)
    a_uid: Mapped[str] = mapped_column(String(32))  # муфта или кросс
    b_uid: Mapped[str] = mapped_column(String(32))
    geom: Mapped[list] = mapped_column(JSON)
    # основной тип прокладки; если пролёты разные — span_lays: lay_id для каждого пролёта (len = len(geom) - 1)
    lay_id: Mapped[int] = mapped_column(ForeignKey("lay_type.id"))
    span_lays: Mapped[list | None] = mapped_column(JSON)
    mark_id: Mapped[int | None] = mapped_column(ForeignKey("cable_mark.id"))  # NULL = марка кабеля
    pole_uids: Mapped[list] = mapped_column(JSON, default=list)
    reserve_m: Mapped[float | None] = mapped_column(Float)
    fact_len_m: Mapped[float | None] = mapped_column(Float)
    depth_m: Mapped[float | None] = mapped_column(Float)
    height_m: Mapped[float | None] = mapped_column(Float)


class Splice(VersionedMixin, Base):
    """Сварка в муфте: конец волокна (участок, номер) ⟷ конец волокна."""
    __tablename__ = "splice"
    place_uid: Mapped[str] = mapped_column(String(32), index=True)
    a_seg: Mapped[str] = mapped_column(String(32))
    a_fiber: Mapped[int] = mapped_column(Integer)
    b_seg: Mapped[str] = mapped_column(String(32))
    b_fiber: Mapped[int] = mapped_column(Integer)


class Ownership(VersionedMixin, Base):
    """Аренда диапазона волокон. Дата окончания — первый день после аренды."""
    __tablename__ = "ownership"
    cable_uid: Mapped[str] = mapped_column(String(32), index=True)
    f_from: Mapped[int] = mapped_column(Integer)
    f_to: Mapped[int] = mapped_column(Integer)
    org_id: Mapped[int] = mapped_column(ForeignKey("organization.id"))
    date_from: Mapped[date | None] = mapped_column(Date)
    date_to: Mapped[date | None] = mapped_column(Date)
    basis: Mapped[str | None] = mapped_column(String(200))


    @property
    def active(self) -> bool:
        today = date.today()
        return (self.date_from is None or self.date_from <= today) and (self.date_to is None or today < self.date_to)


VERSIONED_MODELS: list[type] = [Pole, Node, Cross, Port, Muff, Cable, Segment, Splice, Ownership]
