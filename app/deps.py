import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .db import call
from .security import decode_token

TOTP_EXEMPT_PATHS = {"/users/me", "/auth/totp/setup", "/auth/totp/enable"}

CLIENT, MANAGER, ADMIN = "Client", "SpaceManager", "PlatformAdmin"
TOTP_ROLES = {MANAGER, ADMIN}

bearer = HTTPBearer(auto_error=False)

def _totp_enabled(user: dict) -> bool:
    v = user.get("is_totp_enabled")
    if v is not None:
        return bool(v)
    a = call("usp_User_GetForLogin", one=True, Email=user["email"])
    return bool(a and a["is_totp_enabled"])

def current_user(request: Request, creds: HTTPAuthorizationCredentials = Depends(bearer)) -> dict:
    if creds is None:
        raise HTTPException(401, "Потрібна автентифікація.", headers={"WWW-Authenticate": "Bearer"})
    try:
        user_id = int(decode_token(creds.credentials)["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(401, "Недійсний або прострочений токен.", headers={"WWW-Authenticate": "Bearer"})
    user = call("usp_User_GetById", one=True, UserId=user_id)
    if not user:
        raise HTTPException(401, "Користувача не знайдено.")
    if user["is_blocked"]:
        raise HTTPException(403, "Обліковий запис заблоковано.")
    if user["role"] in TOTP_ROLES:
        user["is_totp_enabled"] = _totp_enabled(user)
        if not user["is_totp_enabled"] and request.url.path not in TOTP_EXEMPT_PATHS:
            raise HTTPException(
                403, "Для вашої ролі потрібна 2FA: увімкніть її.",
                headers={"X-Auth-Step": "totp_setup_required"},
            )
    return user


def require_roles(*roles: str):
    def dep(user: dict = Depends(current_user)) -> dict:
        if user["role"] not in roles:
            raise HTTPException(403, "Недостатньо прав.")
        return user
    return dep


def get_coworking(coworking_id: int) -> dict:
    c = call("usp_Coworking_GetById", one=True, CoworkingId=coworking_id)
    if not c:
        raise HTTPException(404, "Коворкінг не знайдено.")
    return c


def can_manage(user: dict, coworking: dict) -> bool:
    return user["role"] == ADMIN or (user["role"] == MANAGER and coworking["manager_id"] == user["id"])


def ensure_can_manage(user: dict, coworking_id: int) -> dict:
    c = get_coworking(coworking_id)
    if not can_manage(user, c):
        raise HTTPException(403, "Ви не керуєте цим коворкінгом.")
    return c
