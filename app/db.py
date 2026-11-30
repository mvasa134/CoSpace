"""Тонкий шар над збереженими процедурами.

call("usp_Name", Param=value, ...) -> list[dict] (ключі в snake_case)
call(..., one=True)                -> dict | None
Кожен виклик = окреме з'єднання + commit (ODBC-пул робить це дешевим).
Помилки THROW / тригера / обмежень перетворюються на HTTPException.
"""
import logging
import re
import time

import pyodbc
from fastapi import HTTPException

from .config import get_settings

log = logging.getLogger("api.db")

_STATUS_BY_CODE = {
    50001: 403,  # користувача заблоковано
    50002: 403,  # у чорному списку
    50003: 409,  # місце закрите
    50004: 404,  # не знайдено
    50010: 409,  # email зайнятий
    50011: 409,  # недопустимий перехід статусу
    50012: 409,  # є залежні записи
    50013: 409,  # оплата вже існує
    50020: 429,  # занадто часті листи
    50000: 409,  # RAISERROR з тригера (перетин броней)
    3609: 409,   # транзакцію завершено в тригері
    2627: 409, 2601: 409,  # дублікат unique
    547: 409,    # FK / CHECK
}
_ERR_RE = re.compile(r"\[SQL Server\](.*?)\s*\((\d+)\)", re.S)
_SNAKE_RE = re.compile(r"(?<!^)(?=[A-Z])")


def _snake(name: str) -> str:
    return _SNAKE_RE.sub("_", name).lower()


def _translate(exc: pyodbc.Error) -> HTTPException:
    text = " ".join(str(a) for a in exc.args)
    for msg, code in _ERR_RE.findall(text):
        code = int(code)
        status = _STATUS_BY_CODE.get(code)
        if status is None:
            continue
        if code in (2627, 2601):
            msg = "Такий запис уже існує."
        elif code == 547:
            msg = "Порушення зв'язку або обмеження даних."
        elif code == 3609:
            msg = "Операцію скасовано через конфлікт даних."
        return HTTPException(status, msg.strip())
    log.error("Unhandled DB error: %s", text)
    return HTTPException(500, "Помилка бази даних.")


def _connect(autocommit: bool = False) -> pyodbc.Connection:
    """Azure SQL serverless після простою відповідає помилкою 40613, поки прокидається."""
    last: Exception | None = None
    for attempt in range(4):
        try:
            return pyodbc.connect(get_settings().conn_str, autocommit=autocommit)
        except pyodbc.Error as e:
            last = e
            log.warning("DB connect failed (attempt %s): %s", attempt + 1, e)
            time.sleep(5)
    raise HTTPException(503, "БД недоступна (можливо, прокидається). Спробуйте ще раз.") from last


def call(proc: str, one: bool = False, **params):
    # None не передаємо, щоб спрацювали DEFAULT-значення параметрів процедури
    params = {k: v for k, v in params.items() if v is not None}
    args = ", ".join(f"@{k}=?" for k in params)
    sql = f"EXEC dbo.{proc} {args}".strip()

    conn = _connect()
    try:
        cur = conn.cursor()
        cur.execute(sql, *params.values())
        rows = []
        if cur.description:
            cols = [_snake(c[0]) for c in cur.description]
            rows = [dict(zip(cols, r)) for r in cur.fetchall()]
        conn.commit()
        if one:
            return rows[0] if rows else None
        return rows
    except pyodbc.Error as e:
        conn.rollback()
        raise _translate(e) from e
    finally:
        conn.close()


def ping() -> None:
    conn = _connect()
    try:
        conn.cursor().execute("SELECT 1").fetchone()
    finally:
        conn.close()
