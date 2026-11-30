import base64
import hashlib
import hmac
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

import bcrypt
import jwt
import pyotp
from cryptography.fernet import Fernet

from .config import get_settings


# ---------- паролі ----------
def _prehash(password: str) -> bytes:
    # bcrypt відхиляє >72 байт -> попередньо стискаємо SHA-256
    return base64.b64encode(hashlib.sha256(password.encode()).digest())


def hash_password(password: str) -> str:
    return bcrypt.hashpw(_prehash(password), bcrypt.gensalt()).decode()


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(_prehash(password), hashed.encode())
    except ValueError:
        return False


# ---------- JWT ----------
def create_access_token(user_id: int) -> tuple[str, int]:
    s = get_settings()
    now = datetime.now(timezone.utc)
    exp = now + timedelta(minutes=s.jwt_expire_min)
    token = jwt.encode({"sub": str(user_id), "iat": now, "exp": exp}, s.jwt_secret, algorithm="HS256")
    return token, s.jwt_expire_min * 60


def decode_token(token: str) -> dict:
    return jwt.decode(token, get_settings().jwt_secret, algorithms=["HS256"])


# ---------- TOTP (Google Authenticator) ----------
def _fernet() -> Fernet:
    return Fernet(get_settings().totp_enc_key.encode())


def encrypt_secret(secret: str) -> bytes:
    return _fernet().encrypt(secret.encode())


def decrypt_secret(blob: bytes) -> str:
    return _fernet().decrypt(bytes(blob)).decode()


def new_totp_secret() -> str:
    return pyotp.random_base32()


def provisioning_uri(secret: str, email: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name=get_settings().totp_issuer)


def match_totp_step(secret: str, code: str) -> Optional[int]:
    """Повертає номер 30-с кроку, якщо код валідний (±1 крок), інакше None."""
    code = code.strip().replace(" ", "")
    totp = pyotp.TOTP(secret)
    now_step = int(time.time() // 30)
    for step in (now_step, now_step - 1, now_step + 1):
        if hmac.compare_digest(totp.at(step * 30), code):
            return step
    return None


# ---------- резервні коди ----------
def new_recovery_codes(n: int = 10) -> list[str]:
    return [f"{secrets.token_hex(4)}-{secrets.token_hex(4)}" for _ in range(n)]


def hash_recovery(code: str) -> str:
    return hashlib.sha256(code.strip().lower().replace("-", "").encode()).hexdigest()


# ---------- токени з листів (verify / reset) ----------
def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_email_token() -> tuple[str, str]:
    """(токен для листа, його SHA-256 для БД)"""
    token = secrets.token_urlsafe(32)
    return token, hash_token(token)
