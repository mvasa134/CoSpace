"""Тонкий шар над збереженими процедурами.

call("usp_Name", Param=value, ...) -> list[dict] (ключі в snake_case)
call(..., one=True)                -> dict | None
З'єднання беруться з невеликого власного пулу (DB_POOL_SIZE, 0 = вимкнено), після кожного виклику — commit/rollback.
Помилки THROW / тригера / обмежень перетворюються на HTTPException.
"""
import logging
import os
import re
import threading
import time
from collections import deque

import pyodbc
from fastapi import HTTPException

from .config import get_settings

log = logging.getLogger("api.db")

_STATUS_BY_CODE = {
    50001: 403,
    50002: 403,
    50003: 409,
    50004: 404,
    50010: 409,
    50011: 409,
    50012: 409,
    50013: 409,
    50020: 429,
    50000: 409,
    3609: 409,
    2627: 409, 2601: 409,
    547: 409,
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


# ---------- пул з'єднань ----------
# Нове з'єднання до Azure SQL = TLS + логін (десятки/сотні мс). Тримаємо кілька «чистих»
# з'єднань (після commit/rollback) і віддаємо їх наступним запитам. Застарілі (>MAX_IDLE) закриваємо.
POOL_SIZE = int(os.getenv("DB_POOL_SIZE", "8"))
POOL_MAX_IDLE = float(os.getenv("DB_POOL_MAX_IDLE", "60"))
_pool: deque = deque()
_pool_lock = threading.Lock()
_CONN_LOST_STATES = ("08S01", "08001", "08003", "08S02", "08007")


def _close_quietly(conn) -> None:
    try:
        conn.close()
    except Exception:
        pass


def _acquire():
    """-> (connection, from_pool)"""
    if POOL_SIZE > 0:
        now = time.monotonic()
        while True:
            with _pool_lock:
                item = _pool.pop() if _pool else None
            if item is None:
                break
            conn, ts = item
            if now - ts <= POOL_MAX_IDLE:
                return conn, True
            _close_quietly(conn)
    return _connect(), False


def _release(conn, reusable: bool) -> None:
    if POOL_SIZE > 0 and reusable:
        with _pool_lock:
            if len(_pool) < POOL_SIZE:
                _pool.append((conn, time.monotonic()))
                return
    _close_quietly(conn)


def _conn_lost(exc: pyodbc.Error) -> bool:
    state = str(exc.args[0]) if exc.args else ""
    return state in _CONN_LOST_STATES or "Communication link failure" in " ".join(map(str, exc.args))


def call(proc: str, one: bool = False, **params):
    params = {k: v for k, v in params.items() if v is not None}
    args = ", ".join(f"@{k}=?" for k in params)
    sql = f"EXEC dbo.{proc} {args}".strip()

    for attempt in (1, 2):
        conn, from_pool = _acquire()
        reusable = False
        try:
            cur = conn.cursor()
            cur.execute(sql, *params.values())
            rows = []
            if cur.description:
                cols = [_snake(c[0]) for c in cur.description]
                rows = [dict(zip(cols, r)) for r in cur.fetchall()]
            conn.commit()
            reusable = True
            if one:
                return rows[0] if rows else None
            return rows
        except pyodbc.Error as e:
            try:
                conn.rollback()
            except Exception:
                pass
            if from_pool and attempt == 1 and _conn_lost(e):
                log.warning("Pooled DB connection was stale, retrying with a fresh one: %s", e)
                continue
            raise _translate(e) from e
        finally:
            _release(conn, reusable)


def ping() -> None:
    conn = _connect()
    try:
        conn.cursor().execute("SELECT 1").fetchone()
    finally:
        conn.close()
