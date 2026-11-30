from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=("../.env", ".env"), extra="ignore")

    db_server: str = "localhost"
    db_name: str = "CoworkingDB"
    db_user: str = ""
    db_password: str = ""
    db_driver: str = "ODBC Driver 18 for SQL Server"
    db_trust_cert: bool = False   # для Azure SQL сертифікат валідний -> False

    jwt_secret: str
    jwt_expire_min: int = 60
    totp_enc_key: str          # Fernet key (шифрування TOTP-секретів у БД)
    totp_issuer: str = "CoworkingBooking"
    cors_origins: str = "*"

    # --- SMTP (порожній smtp_host = dev-режим: лист не відправляється, а друкується в лог) ---
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_starttls: bool = True      # порт 587
    smtp_ssl: bool = False          # порт 465 (неявний TLS); тоді smtp_starttls ігнорується
    smtp_from: str = "no-reply@example.com"
    smtp_from_name: str = "Coworking"

    # --- листи ---
    require_email_verification: bool = True
    verify_token_ttl_hours: int = 24
    reset_token_ttl_minutes: int = 60
    verify_url_template: str = "{token}"
    reset_url_template: str = "{token}"

    @property
    def conn_str(self) -> str:
        parts = [
            f"DRIVER={{{self.db_driver}}}",
            f"SERVER={self.db_server}",
            f"DATABASE={self.db_name}",
        ]
        if self.db_user:
            pwd = self.db_password.replace("}", "}}")
            parts += [f"UID={self.db_user}", f"PWD={{{pwd}}}"]
        else:
            parts.append("Trusted_Connection=yes")
        parts.append("Encrypt=yes")
        parts.append(f"TrustServerCertificate={'yes' if self.db_trust_cert else 'no'}")
        parts.append("Connection Timeout=30")
        return ";".join(parts) + ";"


@lru_cache
def get_settings() -> Settings:
    return Settings()
