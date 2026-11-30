"""Накатывает схему и процедуры из db/init.sql в БД (Azure SQL или локальный SQL Server).

    python scripts/deploy_db.py                # полная схема + процедуры (если БД пустая) или обновление процедур
    python scripts/deploy_db.py --procs-only   # только хранимые процедуры (CREATE OR ALTER, идемпотентно)
    python scripts/deploy_db.py --app-user     # + создать ограниченного пользователя coworking_api (EXECUTE only)

Параметры читаются из .env (DB_SERVER, DB_NAME, DB_USER, DB_PASSWORD, DB_DRIVER, DB_TRUST_CERT).
Для --app-user дополнительно нужен APP_DB_PASSWORD.
"""
import argparse
import os
import re
import sys
from pathlib import Path

import pyodbc
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

INIT_SQL = ROOT / "db" / "init.sql"
GO_RE = re.compile(r"^\s*GO\s*$", re.IGNORECASE | re.MULTILINE)
DB_STMT_RE = re.compile(r"^(CREATE|ALTER)\s+DATABASE\b", re.IGNORECASE)
PROC_HEADER_RE = re.compile(
    r"\bCREATE\s+(?:OR\s+ALTER\s+)?PROC(?:EDURE)?\b",
    re.IGNORECASE,
)


def conn_str(db_name: str | None = None) -> str:
    env = os.environ
    parts = [
        f"DRIVER={{{env.get('DB_DRIVER', 'ODBC Driver 18 for SQL Server')}}}",
        f"SERVER={env['DB_SERVER']}",
        f"DATABASE={db_name or env.get('DB_NAME', 'cospace')}",
        f"UID={env['DB_USER']}",
        "PWD={" + env["DB_PASSWORD"].replace("}", "}}") + "}",
        "Encrypt=yes",
        f"TrustServerCertificate={'yes' if env.get('DB_TRUST_CERT', 'false').lower() == 'true' else 'no'}",
        "Connection Timeout=60",
    ]
    return ";".join(parts) + ";"


def _strip_comments(sql: str) -> str:
    return re.sub(r"/\*.*?\*/|--[^\r\n]*", "", sql, flags=re.DOTALL).strip()


def iter_batches(path: Path, procs_only: bool = False) -> list[str]:
    text = path.read_text(encoding="utf-8-sig")
    result: list[str] = []
    for raw in GO_RE.split(text):
        stmt = raw.strip()
        if not stmt:
            continue
        cleaned = _strip_comments(stmt)
        if not cleaned or DB_STMT_RE.match(cleaned):
            continue

        is_proc = bool(PROC_HEADER_RE.search(cleaned))
        if procs_only and not is_proc:
            continue

        if is_proc:
            stmt = PROC_HEADER_RE.sub("CREATE OR ALTER PROCEDURE", stmt, count=1)

        result.append(stmt)
    return result


def run_init(cur, path: Path, procs_only: bool = False) -> None:
    if not path.exists():
        print(f"!! файл не найден: {path}")
        sys.exit(1)

    batches = iter_batches(path, procs_only=procs_only)
    mode = "процедур" if procs_only else "объектов схемы и процедур"
    print(f">> {path.name}: выполняю {len(batches)} batch(es) ({mode})")

    for i, batch in enumerate(batches, 1):
        try:
            cur.execute(batch)
            while cur.nextset():
                pass
        except pyodbc.Error as e:
            print(f"!! ошибка в batch #{i} файла {path.name}:\n{batch[:300]}...\n{e}")
            sys.exit(1)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--procs-only", action="store_true", help="Обновить только хранимые процедуры")
    ap.add_argument("--app-user", action="store_true", help="Создать пользователя coworking_api с правами EXECUTE")
    args = ap.parse_args()

    conn = pyodbc.connect(conn_str(), autocommit=True)
    cur = conn.cursor()

    schema_exists = bool(cur.execute("SELECT OBJECT_ID(N'dbo.Users', N'U')").fetchone()[0])

    if args.procs_only:
        run_init(cur, INIT_SQL, procs_only=True)
    elif schema_exists:
        print(">> таблицы уже существуют, обновляю только хранимые процедуры")
        run_init(cur, INIT_SQL, procs_only=True)
    else:
        run_init(cur, INIT_SQL, procs_only=False)

    if args.app_user:
        pwd = os.environ["APP_DB_PASSWORD"].replace("'", "''")
        cur.execute(
            "IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = N'coworking_api') "
            f"CREATE USER [coworking_api] WITH PASSWORD = N'{pwd}'"
        )
        cur.execute("GRANT EXECUTE ON SCHEMA::dbo TO [coworking_api]")
        print(">> пользователь coworking_api создан (только EXECUTE). Укажи его в DB_USER/DB_PASSWORD для API.")

    cur.close()
    conn.close()
    print(">> готово")


if __name__ == "__main__":
    main()