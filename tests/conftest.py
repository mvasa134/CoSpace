"""Pytest configuration and common fixtures for CoSpace tests."""
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Generator

import pyodbc
import pytest
from fastapi.testclient import TestClient
from pydantic_settings import SettingsConfigDict
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.main import app
from app.config import Settings, get_settings
from app.schemas import to_db_dt
from app.security import create_access_token, new_totp_secret

TEST_DB_NAME = "cospace"
SQL_INIT_FILE = ROOT / "db" / "init.sql"
LOCAL_CANDIDATES = [
    "DESKTOP-5T8DNA4",
    "localhost",
    r"(localdb)\MSSQLLocalDB",
]

def _read_sql(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    return raw.decode("utf-8-sig")
def _detect_local_server() -> str:
    """Находит работающий локальный SQL Server / LocalDB без обращения к .env."""
    for srv in LOCAL_CANDIDATES:
        try:
            cs = (
                f"DRIVER={{ODBC Driver 18 for SQL Server}};"
                f"SERVER={srv};DATABASE=master;"
                f"Trusted_Connection=yes;TrustServerCertificate=yes;Connection Timeout=3;"
            )
            conn = pyodbc.connect(cs, autocommit=True)
            conn.close()
            return srv
        except pyodbc.Error:
            continue
    return r"(localdb)\MSSQLLocalDB"


class AppTestSettings(Settings):
    """Полностью автономные настройки тестов (игнорируют .env)."""
    __test__ = False
    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    db_driver: str = "ODBC Driver 18 for SQL Server"
    db_server: str = r"(localdb)\MSSQLLocalDB"
    db_name: str = TEST_DB_NAME
    db_user: str = ""
    db_password: str = ""
    db_trust_cert: bool = True

    jwt_secret: str = "test-secret-key-for-testing-only"
    jwt_expire_min: int = 60
    totp_enc_key: str = "V8ZUoa0b41F-tpj3bQilzQABUj759HPR9npeu_YoZJg="
    totp_issuer: str = "CoSpace Test"
    cors_origins: str = "http://localhost:3000"
    require_email_verification: bool = False
    verify_token_ttl_hours: int = 24
    reset_token_ttl_minutes: int = 15

    @property
    def conn_str(self) -> str:
        auth = (
            f"UID={self.db_user};PWD={self.db_password};"
            if self.db_user and self.db_password
            else "Trusted_Connection=yes;"
        )
        return (
            f"DRIVER={{{self.db_driver}}};"
            f"SERVER={self.db_server};"
            f"DATABASE={self.db_name};"
            f"{auth}"
            f"TrustServerCertificate={'yes' if self.db_trust_cert else 'no'};"
            f"Connection Timeout=15;"
        )

    def master_conn_str(self) -> str:
        return re.sub(
            r"DATABASE=[^;]+",
            "DATABASE=master",
            self.conn_str,
            flags=re.IGNORECASE,
        )


def _exec_sql_file(conn_str: str, path: Path) -> None:
    sql_text = _read_sql(path)
    batches = re.split(r"^\s*GO\s*$", sql_text, flags=re.IGNORECASE | re.MULTILINE)
    conn = pyodbc.connect(conn_str, autocommit=True)
    cur = conn.cursor()
    try:
        for batch in batches:
            stmt = batch.strip()
            if not stmt:
                continue
            cleaned = re.sub(r"/\*.*?\*/|--[^\r\n]*", "", stmt, flags=re.DOTALL).strip()
            if not cleaned or re.match(r"^(CREATE|ALTER)\s+DATABASE\b", cleaned, flags=re.IGNORECASE):
                continue
            cur.execute(stmt)
    finally:
        cur.close()
        conn.close()


@pytest.fixture(scope="session")
def test_settings() -> AppTestSettings:
    return AppTestSettings(db_server=_detect_local_server())


@pytest.fixture(scope="session", autouse=True)
def override_settings(test_settings: AppTestSettings) -> Generator[None, None, None]:
    mp = pytest.MonkeyPatch()
    app.dependency_overrides[get_settings] = lambda: test_settings
    for target in (
        "app.db.get_settings",
        "app.routers.auth.get_settings",
        "app.security.get_settings",
        "app.mailer.get_settings",
        "app.deps.get_settings",
    ):
        mp.setattr(target, lambda: test_settings, raising=False)
    yield
    mp.undo()
    app.dependency_overrides.clear()


@pytest.fixture(scope="session", autouse=True)
def isolated_test_database(test_settings: AppTestSettings, override_settings):
    """Создаёт чистую локальную БД CoworkingTest перед тестами и удаляет после."""
    if not SQL_INIT_FILE.exists():
        yield False
        return

    print(f"\n[pytest] Создаю локальную БД {TEST_DB_NAME} на {test_settings.db_server}...", flush=True)
    master_conn = pyodbc.connect(test_settings.master_conn_str(), autocommit=True)
    cur = master_conn.cursor()
    cur.execute(
        f"""
        IF DB_ID(N'{TEST_DB_NAME}') IS NOT NULL
        BEGIN
            ALTER DATABASE [{TEST_DB_NAME}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE;
            DROP DATABASE [{TEST_DB_NAME}];
        END;
        CREATE DATABASE [{TEST_DB_NAME}];
        """
    )
    cur.close()
    master_conn.close()

    _exec_sql_file(test_settings.conn_str, SQL_INIT_FILE)
    print(f"[pytest] Локальная БД {TEST_DB_NAME} готова.", flush=True)

    yield True

    cleanup_conn = pyodbc.connect(test_settings.master_conn_str(), autocommit=True)
    cleanup_cur = cleanup_conn.cursor()
    cleanup_cur.execute(
        f"""
        IF DB_ID(N'{TEST_DB_NAME}') IS NOT NULL
        BEGIN
            ALTER DATABASE [{TEST_DB_NAME}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE;
            DROP DATABASE [{TEST_DB_NAME}];
        END;
        """
    )
    cleanup_cur.close()
    cleanup_conn.close()


# ==================== Test Client ====================
@pytest.fixture(scope="module")
def client() -> Generator[TestClient, None, None]:
    with TestClient(app) as c:
        yield c

class _SmartCallMock(MagicMock):
    @MagicMock.side_effect.setter
    def side_effect(self, value):
        if isinstance(value, (list, tuple)):
            it = iter(value)

            def _seq_call(name, one=False, **kw):
                if name == "usp_Booking_ExtraGet":
                    return None if kw.get("BookingId") else []
                try:
                    res = next(it)
                except StopIteration:
                    if name == "usp_User_GetById":
                        return {
                            "id": kw.get("UserId", 1),
                            "email": "test@example.com",
                            "full_name": "Test User",
                            "phone": "+380501234567",
                            "role": "Client",
                            "is_blocked": False,
                            "is_email_verified": True,
                            "is_totp_enabled": False,
                        }
                    if name == "usp_Workspace_GetById":
                        return {
                            "id": kw.get("WorkspaceId", 1),
                            "coworking_id": 1,
                            "type": "Desk",
                            "price_per_hour": 10.0,
                            "is_open_for_booking": True,
                        }
                    if name == "usp_Coworking_GetById":
                        return {
                            "id": kw.get("CoworkingId", 1),
                            "name": "Test Coworking",
                            "address": "123 Test St",
                            "manager_id": 3,
                        }
                    raise AssertionError(f"Неожиданный вызов процедуры: {name}({kw})") from None

                if name == "usp_User_GetById" and isinstance(res, dict):
                    res.setdefault("is_totp_enabled", res.get("role") in {"SpaceManager", "PlatformAdmin"})
                return res

            MagicMock.side_effect.fset(self, _seq_call)
        else:
            MagicMock.side_effect.fset(self, value)
# ==================== Database Mocking / Real DB ====================
@pytest.fixture(autouse=True)
def mock_db(request):
    """Для обычных юнит-тестов мокает БД; если передана фикстура `real_db` — работает с CoworkingTest."""
    if "real_db" in request.fixturenames:
        yield None
        return

    with patch("app.deps.call", new_callable=_SmartCallMock) as mock_call, \
         patch("app.routers.auth.call", mock_call), \
         patch("app.routers.users.call", mock_call), \
         patch("app.routers.coworkings.call", mock_call), \
         patch("app.routers.bookings.call", mock_call), \
         patch("app.routers.audit.call", mock_call), \
         patch("app.audit.call", mock_call):
        yield mock_call

@pytest.fixture
def real_db(isolated_test_database):
    """Подключает тест напрямую к локальной тестовой БД CoworkingTest."""
    if not isolated_test_database:
        pytest.skip(f"Не найден файл схемы {SQL_INIT_FILE}")
    yield


@pytest.fixture
def db(mock_db, registered_user):
    responses = {
        "usp_AuditLog_Add": None,
        "usp_EmailToken_Create": None,
        "usp_User_MarkEmailVerified": None,
        "usp_Auth_ChangePassword": None,
        "usp_Auth_SetTotpSecret": None,
        "usp_Auth_EnableTotp": None,
        "usp_Auth_DisableTotp": None,
        "usp_Auth_RegisterTotpStep": {"accepted": True},
        "usp_RecoveryCode_Clear": None,
        "usp_RecoveryCode_Add": None,
        "usp_User_GetById": registered_user,
        "usp_User_GetForLogin": {"is_totp_enabled": True},
        "usp_Booking_ExtraGet": lambda **kw: None if kw.get("BookingId") else [],
    }

    def fake_call(name, one=False, **kw):
        if name not in responses:
            raise AssertionError(f"Unexpected stored procedure: {name}")
        r = responses[name]
        return r(**kw) if callable(r) else r

    mock_db.side_effect = fake_call
    return responses


@pytest.fixture
def mock_db_connect():
    with patch("app.db._connect") as mock_connect:
        yield mock_connect


# ==================== Auth Fixtures ====================
@pytest.fixture
def test_password() -> str:
    return "TestPass123"


@pytest.fixture
def test_user_data(test_password: str) -> dict:
    return {
        "email": "test@example.com",
        "password": test_password,
        "full_name": "Test User",
        "phone": "+380501234567",
    }


@pytest.fixture
def registered_user(test_user_data: dict) -> dict:
    return {
        "id": 1,
        "email": test_user_data["email"],
        "role": "Client",
        "is_blocked": False,
        "is_email_verified": True,
        "is_totp_enabled": False,
    }


@pytest.fixture
def auth_token(registered_user: dict) -> str:
    token, _ = create_access_token(registered_user["id"])
    return token


@pytest.fixture
def auth_headers(auth_token: str) -> dict:
    return {"Authorization": f"Bearer {auth_token}"}


@pytest.fixture
def admin_user() -> dict:
    return {
        "id": 2,
        "email": "admin@example.com",
        "role": "PlatformAdmin",
        "is_blocked": False,
        "is_email_verified": True,
        "is_totp_enabled": True,
    }


@pytest.fixture
def admin_token(admin_user: dict) -> str:
    token, _ = create_access_token(admin_user["id"])
    return token


@pytest.fixture
def admin_headers(admin_token: str) -> dict:
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture
def manager_user() -> dict:
    return {
        "id": 3,
        "email": "manager@example.com",
        "role": "SpaceManager",
        "is_blocked": False,
        "is_email_verified": True,
        "is_totp_enabled": True,
    }


@pytest.fixture
def manager_token(manager_user: dict) -> str:
    token, _ = create_access_token(manager_user["id"])
    return token


@pytest.fixture
def manager_headers(manager_token: str) -> dict:
    return {"Authorization": f"Bearer {manager_token}"}


# ==================== Coworking & Booking Fixtures ====================
@pytest.fixture
def sample_coworking() -> dict:
    return {
        "id": 1,
        "name": "Test Coworking",
        "address": "123 Test St",
        "amenities": "WiFi, Coffee, AC",
        "manager_id": 3,
        "workspace_count": 5,
    }


@pytest.fixture
def sample_workspace() -> dict:
    return {
        "id": 1,
        "coworking_id": 1,
        "type": "Desk",
        "price_per_hour": 10.00,
        "is_open_for_booking": True,
    }


@pytest.fixture
def sample_booking() -> dict:
    now = datetime.now(timezone.utc)
    return {
        "id": 1,
        "user_id": 1,
        "email": "test@example.com",
        "workspace_id": 1,
        "workspace_type": "Desk",
        "coworking_id": 1,
        "coworking_name": "Test Coworking",
        "price_per_hour": 10.00,
        "start_time": to_db_dt(now + timedelta(hours=1)),
        "end_time": to_db_dt(now + timedelta(hours=3)),
        "status": "Pending",
    }


@pytest.fixture
def totp_secret() -> str:
    return new_totp_secret()


@pytest.fixture
def future_datetime() -> datetime:
    return datetime.now(timezone.utc) + timedelta(days=1)


@pytest.fixture
def future_datetime_range(future_datetime: datetime) -> tuple[datetime, datetime]:
    start = future_datetime.replace(hour=10, minute=0, second=0, microsecond=0)
    end = start + timedelta(hours=2)
    return start, end