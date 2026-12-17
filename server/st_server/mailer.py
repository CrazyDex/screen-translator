"""Отправка кода входа на почту через SMTP (переменные ST_SMTP_HOST, ST_SMTP_PORT, ST_SMTP_USER,
ST_SMTP_PASSWORD, ST_SMTP_FROM). Без них код пишется в журнал сервера — только для проверки."""
from __future__ import annotations

import logging
import os
import smtplib
from email.message import EmailMessage

log = logging.getLogger("st_server.mail")


def send_code(email: str, code: str) -> None:
    host = os.environ.get("ST_SMTP_HOST")
    if not host:
        log.warning("SMTP не настроен: код входа для %s — %s", email, code)
        return
    msg = EmailMessage()
    msg["Subject"] = f"Код входа в Screen Translator: {code}"
    msg["From"] = os.environ.get("ST_SMTP_FROM", os.environ.get("ST_SMTP_USER", ""))
    msg["To"] = email
    msg.set_content(f"Ваш код входа: {code}\n\nОн действует 15 минут. Если вы не входили в Screen Translator, "
                    "просто удалите это письмо.")
    port = int(os.environ.get("ST_SMTP_PORT", "465"))
    with (smtplib.SMTP_SSL(host, port, timeout=20) if port == 465 else smtplib.SMTP(host, port, timeout=20)) as s:
        if port != 465:
            s.starttls()
        if os.environ.get("ST_SMTP_USER"):
            s.login(os.environ["ST_SMTP_USER"], os.environ.get("ST_SMTP_PASSWORD", ""))
        s.send_message(msg)
