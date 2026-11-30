"""Відправка листів через SMTP (stdlib smtplib, без зайвих залежностей).

Якщо SMTP_HOST не задано - dev-режим: лист не відправляється, а друкується в лог
(зручно локально, але НЕ лишай так у проді: у логах будуть посилання з токенами).
"""
import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from .config import get_settings

log = logging.getLogger("api.mail")


def send_email(to: str, subject: str, text: str, raise_errors: bool = False) -> None:
    s = get_settings()
    if not s.smtp_host:
        log.warning("SMTP не налаштовано, лист НЕ відправлено.\nTo: %s\nSubject: %s\n\n%s", to, subject, text)
        return

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((s.smtp_from_name, s.smtp_from))
    msg["To"] = to
    msg["Message-ID"] = make_msgid()
    msg.set_content(text)

    ctx = ssl.create_default_context()
    try:
        if s.smtp_ssl:
            with smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, context=ctx, timeout=20) as srv:
                _deliver(srv, s, msg)
        else:
            with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=20) as srv:
                srv.ehlo()
                if s.smtp_starttls:
                    srv.starttls(context=ctx)
                    srv.ehlo()
                _deliver(srv, s, msg)
    except (smtplib.SMTPException, OSError):
        log.exception("Не вдалося відправити лист на %s", to)
        if raise_errors:
            raise


def _deliver(srv: smtplib.SMTP, s, msg: EmailMessage) -> None:
    if s.smtp_user:
        srv.login(s.smtp_user, s.smtp_password)
    srv.send_message(msg)


# ---------- шаблони ----------
def send_verification(to: str, token: str) -> None:
    s = get_settings()
    send_email(
        to, "Підтвердіть email",
        f"Вітаємо!\n\nЩоб підтвердити email, вставте токен у відповідне вікно (діє {s.verify_token_ttl_hours} год.):\n"
        f"{token}\n\nЯкщо ви не реєструвалися, просто проігноруйте цей лист.",
    )


def send_password_reset(to: str, token: str) -> None:
    s = get_settings()
    send_email(
        to, "Скидання пароля",
        f"Ми отримали запит на скидання пароля. Токен діє {s.reset_token_ttl_minutes} хв.:\n"
        f"{token}\n\nЯкщо це були не ви, проігноруйте лист: пароль залишиться попереднім.",
    )


def send_password_changed(to: str) -> None:
    send_email(
        to, "Пароль змінено",
        "Пароль до вашого акаунта щойно змінено.\n\n"
        "Якщо це були не ви, негайно скиньте пароль через «Забули пароль» і зверніться до адміністратора.",
    )
