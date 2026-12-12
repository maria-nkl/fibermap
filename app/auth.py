"""Вход, сессии, роли, CSRF."""
from __future__ import annotations

import secrets

from fastapi import Depends, HTTPException, Request
from pwdlib import PasswordHash
from sqlalchemy.orm import Session

from app.db import get_session
from app.models import ChangeSet, User

_hasher = PasswordHash.recommended()  # Argon2


def hash_password(pwd: str) -> str:
    return _hasher.hash(pwd)


def verify_password(pwd: str, hashed: str) -> bool:
    try:
        return _hasher.verify(pwd, hashed)
    except Exception:  # noqa: BLE001 — повреждённый хэш = неверный пароль
        return False


class NeedLogin(Exception):
    pass


def csrf_token(request: Request) -> str:
    tok = request.session.get("csrf")
    if not tok:
        tok = secrets.token_urlsafe(24)
        request.session["csrf"] = tok
    return tok


def current_user(request: Request, s: Session = Depends(get_session)) -> User:
    uid = request.session.get("uid")
    user = s.get(User, uid) if uid else None
    if user is None or user.is_blocked or user.is_deleted:
        request.session.pop("uid", None)
        raise NeedLogin()
    return user


def current_draft(request: Request, s: Session, user: User) -> ChangeSet | None:
    """Черновик, открытый пользователем в этой сессии (только для редакторов)."""
    did = request.session.get("draft_id")
    if not did or not user.can_edit:
        return None
    d = s.get(ChangeSet, did)
    if d is None or d.status not in ("draft", "review") or not can_view_draft(user, d):
        request.session.pop("draft_id", None)
        return None
    return d


def can_view_draft(user: User, draft: ChangeSet) -> bool:
    return user.is_admin or (user.can_edit and draft.author_id == user.id)


def can_edit_draft(user: User, draft: ChangeSet | None) -> bool:
    return bool(draft and can_view_draft(user, draft) and
                (draft.status == "draft" or (user.is_admin and draft.status == "review")))


def require_editor(user: User = Depends(current_user)) -> User:
    if not user.can_edit:
        raise HTTPException(403, "Недостаточно прав")
    return user


def require_admin(user: User = Depends(current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(403, "Только для администратора")
    return user


async def check_csrf(request: Request) -> None:
    """Для изменяющих запросов: токен в заголовке X-CSRF-Token или в поле формы csrf."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    expected = request.session.get("csrf")
    got = request.headers.get("x-csrf-token")
    if not got and request.headers.get("content-type", "").startswith(("application/x-www-form-urlencoded",
                                                                       "multipart/form-data")):
        form = await request.form()
        got = form.get("csrf")
    if not expected or not got or not secrets.compare_digest(str(got), expected):
        raise HTTPException(403, "Сессия устарела — обновите страницу")
