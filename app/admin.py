"""Админка (SQLAdmin): справочники, пользователи, журнал. Доступ — только администратору.

Удаление в админке мягкое: запись помечается is_deleted и скрывается из списков.
"""
from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from sqladmin import Admin, ModelView
from sqladmin.authentication import AuthenticationBackend
from sqlalchemy import select
from starlette.requests import Request
from wtforms import FloatField, PasswordField, SelectField
from wtforms.validators import InputRequired, NumberRange

from app.auth import hash_password, verify_password
from app.config import BASE_DIR, SECRET_KEY
from app.db import SessionLocal, engine
from app.models import (
    ROLES, AuditLog, CableMark, ChangeSet, ColorScheme, ConnectorType, CrossType, FiberType, LayType, MuffType,
    Organization, PoleType, User,
)


class SessionAuth(AuthenticationBackend):
    async def login(self, request: Request) -> bool:
        form = await request.form()
        with SessionLocal() as s:
            u = s.scalar(select(User).where(User.login == str(form.get("username", ""))))
            if u and u.is_admin and not u.is_blocked and not u.is_deleted and verify_password(
                    str(form.get("password", "")), u.password_hash):
                request.session["uid"] = u.id
                return True
        return False

    async def logout(self, request: Request) -> bool:
        request.session.clear()
        return True

    async def authenticate(self, request: Request) -> bool:
        uid = request.session.get("uid")
        if not uid:
            return False
        with SessionLocal() as s:
            u = s.get(User, uid)
            return bool(u and u.is_admin and not u.is_blocked and not u.is_deleted)


class SoftView(ModelView):
    category = "Справочники"
    can_export = False

    def list_query(self, request: Request):
        return select(self.model).where(self.model.is_deleted.is_(False))

    async def delete_model(self, request: Request, pk: Any) -> None:
        with SessionLocal() as s:
            obj = s.get(self.model, int(pk))
            if obj is not None:
                obj.is_deleted = True
                s.commit()


class OrganizationAdmin(SoftView, model=Organization):
    name, name_plural, icon = "Организация", "Организации", "fa-solid fa-building"
    column_list = [Organization.id, Organization.name, Organization.short_name, Organization.inn,
                   Organization.owns_cables, Organization.owns_poles]
    column_searchable_list = [Organization.name]
    form_excluded_columns = [Organization.is_deleted]
    column_labels = {"name": "Наименование", "short_name": "Краткое", "inn": "ИНН", "contacts": "Контакты",
                     "note": "Примечание", "owns_cables": "Собственник кабеля", "owns_poles": "Собственник опор"}


class CableOrganizationAdmin(OrganizationAdmin):
    identity = "cable-owners"
    name_plural = "Собственники кабелей"
    can_create = can_edit = can_delete = False

    def list_query(self, request: Request):
        return super().list_query(request).where(Organization.owns_cables.is_(True))


class PoleOrganizationAdmin(OrganizationAdmin):
    identity = "pole-owners"
    name_plural = "Собственники опор"
    can_create = can_edit = can_delete = False

    def list_query(self, request: Request):
        return super().list_query(request).where(Organization.owns_poles.is_(True))


class ColorSchemeAdmin(SoftView, model=ColorScheme):
    name, name_plural, icon = "Схема маркировки", "Схемы маркировки", "fa-solid fa-palette"
    column_list = [ColorScheme.id, ColorScheme.name]
    form_excluded_columns = [ColorScheme.is_deleted]
    column_labels = {"name": "Наименование", "colors": "Цвета (JSON: name, hex, mark)"}


class FiberTypeAdmin(SoftView, model=FiberType):
    name, name_plural, icon = "Тип волокна", "Типы волокна", "fa-solid fa-wave-square"
    column_list = [FiberType.id, FiberType.code, FiberType.mode]
    form_excluded_columns = [FiberType.is_deleted]
    column_labels = {"code": "Обозначение", "mode": "Режим (SM/MM)"}


class CableMarkAdmin(SoftView, model=CableMark):
    name, name_plural, icon = "Марка кабеля", "Марки кабеля", "fa-solid fa-grip-lines"
    column_list = [CableMark.id, CableMark.name, CableMark.modules, CableMark.per_module, CableMark.fiber_type]
    form_excluded_columns = [CableMark.is_deleted]
    column_labels = {"name": "Марка", "manufacturer": "Производитель", "fiber_type": "Тип волокна",
                     "modules": "Модулей", "per_module": "Волокон в модуле", "module_scheme": "Маркировка модулей",
                     "fiber_scheme": "Маркировка волокон", "allowed_lay": "Допустимая прокладка (JSON)",
                     "diameter_mm": "Диаметр, мм", "tensile_kn": "Растяжение, кН", "note": "Примечание"}


class ConnectorTypeAdmin(SoftView, model=ConnectorType):
    name, name_plural, icon = "Тип разъёма", "Типы разъёмов", "fa-solid fa-plug"
    column_list = [ConnectorType.id, ConnectorType.name, ConnectorType.polish]
    form_excluded_columns = [ConnectorType.is_deleted]
    column_labels = {"name": "Тип", "polish": "Полировка"}


class MuffTypeAdmin(SoftView, model=MuffType):
    name, name_plural, icon = "Тип муфты", "Типы муфт", "fa-solid fa-circle"
    column_list = [MuffType.id, MuffType.name, MuffType.entries, MuffType.max_splices, MuffType.purpose]
    form_excluded_columns = [MuffType.is_deleted]
    column_labels = {"name": "Наименование", "manufacturer": "Производитель", "entries": "Вводов",
                     "max_splices": "Макс. сварок", "purpose": "Назначение"}


class CrossTypeAdmin(SoftView, model=CrossType):
    name, name_plural, icon = "Тип кросса", "Типы кроссов", "fa-solid fa-server"
    column_list = [CrossType.id, CrossType.name, CrossType.capacity, CrossType.mounting]
    form_excluded_columns = [CrossType.is_deleted]
    column_labels = {"name": "Наименование", "capacity": "Ёмкость", "mounting": "Исполнение",
                     "default_connector": "Разъём по умолчанию"}


class PoleTypeAdmin(SoftView, model=PoleType):
    name, name_plural, icon = "Тип опоры", "Типы опор", "fa-solid fa-tower-broadcast"
    column_list = [PoleType.id, PoleType.name, PoleType.material, PoleType.purpose]
    form_excluded_columns = [PoleType.is_deleted]
    column_labels = {"name": "Наименование", "material": "Материал", "purpose": "Принадлежность"}


class LayTypeAdmin(SoftView, model=LayType):
    name, name_plural, icon = "Тип прокладки", "Типы прокладки", "fa-solid fa-route"
    column_list = [LayType.id, LayType.code, LayType.name, LayType.color, LayType.dash]
    form_excluded_columns = [LayType.is_deleted]
    form_overrides = {"weight": FloatField}
    form_widget_args = {"weight": {"step": "any", "min": "0.1"}, "color": {"type": "color"}}
    form_args = {"code": {"description": "Уникальный код. Воздушная прокладка использует код air."},
                 "weight": {"default": 3.0, "validators": [InputRequired(), NumberRange(min=0.1)]}, "color": {"default": "#1f2328"}}
    column_labels = {"code": "Код", "name": "Наименование", "color": "Цвет", "weight": "Толщина",
                     "dash": "Штрих (например 7 5)"}


class UserAdmin(SoftView, model=User):
    category = "Доступ"
    name, name_plural, icon = "Пользователь", "Пользователи", "fa-solid fa-user"
    column_list = [User.id, User.login, User.full_name, User.role, User.is_blocked]
    column_searchable_list = [User.login, User.full_name]
    form_excluded_columns = [User.is_deleted, User.password_hash]
    form_overrides = {"role": SelectField}
    form_args = {"role": {"choices": list(ROLES.items()), "label": "Роль"}}
    column_labels = {"login": "Логин", "full_name": "ФИО", "role": "Роль", "org_id": "Организация",
                     "is_blocked": "Заблокирован"}

    async def scaffold_form(self, rules=None):
        form = await super().scaffold_form(rules)
        form.new_password = PasswordField("Новый пароль (оставьте пустым, чтобы не менять)")
        return form

    async def on_model_change(self, data: dict, model: Any, is_created: bool, request: Request) -> None:
        pwd = data.pop("new_password", None)
        if pwd:
            model.password_hash = hash_password(pwd)
        elif is_created:
            raise ValueError("Задайте пароль новому пользователю")


class ChangeSetAdmin(ModelView, model=ChangeSet):
    category = "Журнал"
    name, name_plural, icon = "Черновик", "Черновики", "fa-solid fa-code-branch"
    can_create = can_edit = can_delete = False
    column_list = [ChangeSet.number, ChangeSet.title, ChangeSet.status, ChangeSet.author, ChangeSet.created_at,
                   ChangeSet.decided_at]
    column_default_sort = [(ChangeSet.id, True)]


class AuditLogAdmin(ModelView, model=AuditLog):
    category = "Журнал"
    name, name_plural, icon = "Запись журнала", "Журнал изменений", "fa-solid fa-clock-rotate-left"
    can_create = can_edit = can_delete = False
    column_list = [AuditLog.ts, AuditLog.user, AuditLog.draft_number, AuditLog.text]
    column_searchable_list = [AuditLog.text]
    column_default_sort = [(AuditLog.id, True)]


def setup_admin(app: FastAPI) -> Admin:
    admin = Admin(app, engine=engine, title="Учёт ВОЛС · администрирование",
                  templates_dir=str(BASE_DIR / "app" / "templates"),
                  authentication_backend=SessionAuth(secret_key=SECRET_KEY))
    for v in (OrganizationAdmin, CableOrganizationAdmin, PoleOrganizationAdmin, ColorSchemeAdmin, FiberTypeAdmin, CableMarkAdmin, ConnectorTypeAdmin, MuffTypeAdmin,
              CrossTypeAdmin, PoleTypeAdmin, LayTypeAdmin, UserAdmin, ChangeSetAdmin, AuditLogAdmin):
        admin.add_view(v)
    return admin
