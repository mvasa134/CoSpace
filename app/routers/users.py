from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from .. import schemas as s
from ..audit import audit
from ..db import call
from ..deps import ADMIN, current_user, require_roles

router = APIRouter(prefix="/users", tags=["users"])
Admin = require_roles(ADMIN)


@router.get("/me", response_model=s.UserOut)
def me(user: dict = Depends(current_user)):
    if "is_totp_enabled" not in user:   # клиенты: проверка не нужна, но поле отдаём
        a = call("usp_User_GetForLogin", one=True, Email=user["email"])
        user["is_totp_enabled"] = bool(a and a["is_totp_enabled"])
    return user

@router.get("", response_model=list[s.UserOut])
def list_users(
    role: Optional[s.RoleName] = None,
    q: Optional[str] = None,
    offset: int = Query(0, ge=0),
    page_size: int = Query(50, ge=1, le=200),
    _: dict = Depends(Admin),
):
    return call("usp_User_List", Role=role, Search=q, Offset=offset, PageSize=page_size)


@router.get("/{user_id}", response_model=s.UserOut)
def get_user(user_id: int, _: dict = Depends(Admin)):
    u = call("usp_User_GetById", one=True, UserId=user_id)
    if not u:
        raise HTTPException(404, "Користувача не знайдено.")
    return u


@router.put("/{user_id}/role", status_code=204)
def set_role(user_id: int, body: s.RoleIn, admin: dict = Depends(Admin)):
    if user_id == admin["id"]:
        raise HTTPException(400, "Не можна змінити власну роль.")
    call("usp_User_SetRole", UserId=user_id, Role=body.role)
    audit(admin["id"], f"user.set_role #{user_id} -> {body.role}")


@router.put("/{user_id}/blocked", status_code=204)
def set_blocked(user_id: int, body: s.BlockedIn, admin: dict = Depends(Admin)):
    if user_id == admin["id"]:
        raise HTTPException(400, "Не можна заблокувати себе.")
    call("usp_User_SetBlocked", UserId=user_id, IsBlocked=int(body.is_blocked))
    audit(admin["id"], f"user.set_blocked #{user_id} = {body.is_blocked}")


@router.delete("/{user_id}", status_code=204)
def delete_user(user_id: int, admin: dict = Depends(Admin)):
    if user_id == admin["id"]:
        raise HTTPException(400, "Не можна видалити себе.")
    call("usp_User_Delete", UserId=user_id)
    audit(admin["id"], f"user.delete #{user_id}")
