import html
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response
from fastapi.responses import HTMLResponse

from .. import mailer
from .. import schemas as s
from ..audit import audit
from ..config import get_settings
from ..db import call
from ..deps import current_user
from ..schemas import to_db_dt
from ..security import (
    create_access_token, decrypt_secret, encrypt_secret, hash_password, hash_recovery, hash_token,
    match_totp_step, new_email_token, new_recovery_codes, new_totp_secret, provisioning_uri,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["auth"])

_DUMMY_HASH = hash_password("dummy-password")
_UNIFORM = {"detail": "Якщо такий акаунт існує, ми надіслали лист на вказану адресу."}
_PAGE_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
_2FA_REQUIRED_ROLES = {"SpaceManager", "PlatformAdmin"}


# ---------- helpers ----------
def _issue_token(user_id: int, purpose: str, ttl: timedelta) -> str:
    token, token_hash = new_email_token()
    call(
        "usp_EmailToken_Create", UserId=user_id, Purpose=purpose, TokenHash=token_hash,
        ExpiresAt=to_db_dt(datetime.now(timezone.utc) + ttl),
    )
    return token


def _consume(token: str, purpose: str) -> Optional[int]:
    row = call("usp_EmailToken_Consume", one=True, TokenHash=hash_token(token), Purpose=purpose)
    return row["user_id"] if row else None


def _simple_page(text: str, status: int = 200) -> HTMLResponse:
    body = (
        '<!doctype html><html lang="uk"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1"><title>Coworking</title>'
        '<body style="font-family:system-ui;max-width:420px;margin:15vh auto;padding:0 16px">'
        f"<h3>{html.escape(text)}</h3></body></html>"
    )
    return HTMLResponse(body, status_code=status, headers=_PAGE_HEADERS)


_RESET_PAGE = """<!doctype html><html lang="uk"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Скидання пароля</title>
<style>body{font-family:system-ui;max-width:380px;margin:12vh auto;padding:0 16px}
input,button{width:100%;padding:10px;margin:6px 0;font-size:16px;box-sizing:border-box}</style>
<h2>Новий пароль</h2>
<form id="f"><input type="hidden" id="t" value="__TOKEN__">
<input id="p" type="password" minlength="8" maxlength="128" placeholder="Новий пароль (мін. 8 символів)" required>
<button>Змінити пароль</button></form><div id="msg" style="margin-top:12px"></div>
<script>
document.getElementById('f').onsubmit = async (e) => {
  e.preventDefault();
  const r = await fetch(location.pathname, {method: 'POST',
    headers: {'content-type': 'application/json'},
    body: JSON.stringify({token: document.getElementById('t').value, new_password: document.getElementById('p').value})});
  const j = await r.json().catch(() => ({}));
  document.getElementById('msg').textContent = r.ok
    ? 'Пароль змінено. Тепер можна увійти.'
    : (typeof j.detail === 'string' ? j.detail : 'Помилка. Перевірте пароль (мін. 8 символів).');
};
</script></html>"""


# ---------- реєстрація / вхід ----------
@router.post("/register", response_model=s.UserOut, status_code=201)
def register(body: s.RegisterIn, background: BackgroundTasks):
    cfg = get_settings()
    user = call(
        "usp_User_Register", one=True,
        Email=body.email.lower(),
        PasswordHash=hash_password(body.password),
        FullName=body.full_name,
        Phone=body.phone,
        Role="Client",
    )
    audit(user["id"], "register")
    if cfg.require_email_verification:
        token = _issue_token(user["id"], "VerifyEmail", timedelta(hours=cfg.verify_token_ttl_hours))
        background.add_task(mailer.send_verification, user["email"], token)
    return user


@router.post("/login", response_model=s.TokenOut)
def login(body: s.LoginIn, response: Response):
    u = call("usp_User_GetForLogin", one=True, Email=body.email.lower())
    if not u:
        verify_password(body.password, _DUMMY_HASH)
        raise HTTPException(401, "Невірний email або пароль.")
    if not verify_password(body.password, u["password_hash"]):
        raise HTTPException(401, "Невірний email або пароль.")
    if u["is_blocked"]:
        raise HTTPException(403, "Обліковий запис заблоковано.")
    if get_settings().require_email_verification and not u["is_email_verified"]:
        raise HTTPException(
            403, "Підтвердіть email: перегляньте пошту або викличіть /auth/resend-verification.",
            headers={"X-Auth-Step": "email_not_verified"},
        )

    totp_setup_required = False

    if u["is_totp_enabled"]:
        if body.totp_code:
            step = match_totp_step(decrypt_secret(u["totp_secret"]), body.totp_code)
            ok = step is not None and call(
                "usp_Auth_RegisterTotpStep", one=True, UserId=u["id"], Step=step
            )["accepted"]
            if not ok:
                raise HTTPException(401, "Невірний або вже використаний код.")
        elif body.recovery_code:
            ok = call(
                "usp_RecoveryCode_Use", one=True,
                UserId=u["id"], CodeHash=hash_recovery(body.recovery_code),
            )["accepted"]
            if not ok:
                raise HTTPException(401, "Невірний резервний код.")
        else:
            raise HTTPException(
                401, "Потрібен код Google Authenticator (totp_code) або резервний код.",
                headers={"X-Auth-Step": "totp_required"},
            )
    elif u["role"] in _2FA_REQUIRED_ROLES:
        # Для SpaceManager та PlatformAdmin 2FA обов'язкова:
        # видаємо токен для проходження /auth/totp/setup + /auth/totp/enable і просимо фронт відкрити вікно TOTP
        totp_setup_required = True
        response.headers["X-Auth-Step"] = "totp_setup_required"

    audit(u["id"], "login")
    token, ttl = create_access_token(u["id"])
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": ttl,
        "totp_setup_required": totp_setup_required,
    }


# ---------- підтвердження email ----------
@router.post("/verify-email", response_model=s.MessageOut)
def verify_email(body: s.TokenIn):
    uid = _consume(body.token, "VerifyEmail")
    if uid is None:
        raise HTTPException(400, "Посилання недійсне або термін його дії минув.")
    call("usp_User_MarkEmailVerified", UserId=uid)
    audit(uid, "email.verify")
    return {"detail": "Email підтверджено."}


@router.get("/verify-email", response_class=HTMLResponse, include_in_schema=False)
def verify_email_link(token: str):
    """Сюди веде посилання з листа (відкривається в браузері)."""
    uid = _consume(token, "VerifyEmail")
    if uid is None:
        return _simple_page("Посилання недійсне або термін його дії минув.", 400)
    call("usp_User_MarkEmailVerified", UserId=uid)
    audit(uid, "email.verify")
    return _simple_page("Email підтверджено. Тепер можна входити.")


@router.post("/resend-verification", response_model=s.MessageOut, status_code=202)
def resend_verification(body: s.EmailIn, background: BackgroundTasks):
    cfg = get_settings()
    u = call("usp_User_GetByEmail", one=True, Email=body.email.lower())
    if u and not u["is_blocked"] and not u["is_email_verified"]:
        try:
            token = _issue_token(u["id"], "VerifyEmail", timedelta(hours=cfg.verify_token_ttl_hours))
            background.add_task(mailer.send_verification, u["email"], token)
        except HTTPException as e:
            if e.status_code != 429:
                raise
    return _UNIFORM


# ---------- скидання пароля ----------
@router.post("/forgot-password", response_model=s.MessageOut, status_code=202)
def forgot_password(body: s.EmailIn, background: BackgroundTasks):
    cfg = get_settings()
    u = call("usp_User_GetByEmail", one=True, Email=body.email.lower())
    if u and not u["is_blocked"]:
        try:
            token = _issue_token(u["id"], "ResetPassword", timedelta(minutes=cfg.reset_token_ttl_minutes))
            background.add_task(mailer.send_password_reset, u["email"], token)
            audit(u["id"], "password.forgot")
        except HTTPException as e:
            if e.status_code != 429:
                raise
    return _UNIFORM


@router.get("/reset-password", response_class=HTMLResponse, include_in_schema=False)
def reset_password_page(token: str):
    """Проста форма для сценарію без фронтенду. Токен гаситься лише POST-запитом (не GET),
    тому поштові сканери, які відкривають посилання, його не "спалюють"."""
    return HTMLResponse(_RESET_PAGE.replace("__TOKEN__", html.escape(token, quote=True)), headers=_PAGE_HEADERS)


@router.post("/reset-password", response_model=s.MessageOut)
def reset_password(body: s.ResetPasswordIn, background: BackgroundTasks):
    uid = _consume(body.token, "ResetPassword")
    if uid is None:
        raise HTTPException(400, "Посилання недійсне або термін його дії минув.")
    call("usp_Auth_ChangePassword", UserId=uid, NewPasswordHash=hash_password(body.new_password))
    call("usp_User_MarkEmailVerified", UserId=uid)
    user = call("usp_User_GetById", one=True, UserId=uid)
    audit(uid, "password.reset")
    if user:
        background.add_task(mailer.send_password_changed, user["email"])
    return {"detail": "Пароль змінено."}


@router.post("/change-password", status_code=204)
def change_password(body: s.ChangePasswordIn, background: BackgroundTasks, user: dict = Depends(current_user)):
    a = call("usp_User_GetForLogin", one=True, Email=user["email"])
    if not verify_password(body.old_password, a["password_hash"]):
        raise HTTPException(400, "Старий пароль невірний.")
    call("usp_Auth_ChangePassword", UserId=user["id"], NewPasswordHash=hash_password(body.new_password))
    audit(user["id"], "password.change")
    background.add_task(mailer.send_password_changed, user["email"])


# ---------- Google Authenticator (TOTP) ----------
@router.post("/totp/setup", response_model=s.TotpSetupOut)
def totp_setup(user: dict = Depends(current_user)):
    """Крок 1: генерує секрет. Покажіть otpauth_uri як QR-код і попросіть ввести перший код."""
    a = call("usp_User_GetForLogin", one=True, Email=user["email"])
    if a["is_totp_enabled"]:
        raise HTTPException(409, "2FA вже увімкнено.")
    secret = new_totp_secret()
    call("usp_Auth_SetTotpSecret", UserId=user["id"], TotpSecret=encrypt_secret(secret))
    return {"secret": secret, "otpauth_uri": provisioning_uri(secret, user["email"])}


@router.post("/totp/enable", response_model=s.RecoveryCodesOut)
def totp_enable(body: s.TotpCodeIn, user: dict = Depends(current_user)):
    """Крок 2: підтвердження першим кодом -> вмикає 2FA і віддає резервні коди (один раз)."""
    a = call("usp_User_GetForLogin", one=True, Email=user["email"])
    if a["is_totp_enabled"]:
        raise HTTPException(409, "2FA вже увімкнено.")
    if not a["totp_secret"]:
        raise HTTPException(400, "Спочатку викличіть /auth/totp/setup.")
    step = match_totp_step(decrypt_secret(a["totp_secret"]), body.code)
    if step is None:
        raise HTTPException(400, "Невірний код.")

    call("usp_Auth_RegisterTotpStep", UserId=user["id"], Step=step)
    call("usp_Auth_EnableTotp", UserId=user["id"])
    codes = new_recovery_codes()
    call("usp_RecoveryCode_Clear", UserId=user["id"])
    for c in codes:
        call("usp_RecoveryCode_Add", UserId=user["id"], CodeHash=hash_recovery(c))
    audit(user["id"], "totp.enable")
    return {"recovery_codes": codes}


@router.post("/totp/disable", status_code=204)
def totp_disable(body: s.PasswordIn, user: dict = Depends(current_user)):
    if user.get("role") in _2FA_REQUIRED_ROLES:
        raise HTTPException(403, "Для ролей SpaceManager та PlatformAdmin вимкнути 2FA неможливо.")
    a = call("usp_User_GetForLogin", one=True, Email=user["email"])
    if not verify_password(body.password, a["password_hash"]):
        raise HTTPException(400, "Невірний пароль.")
    call("usp_Auth_DisableTotp", UserId=user["id"])
    audit(user["id"], "totp.disable")