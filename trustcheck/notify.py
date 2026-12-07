"""Email the results: the HTML page as the message body, the Excel workbook attached.

Settings come from environment variables, never from the code:
    SMTP_HOST, SMTP_PORT (default 587), SMTP_USER, SMTP_PASSWORD, MAIL_FROM, MAIL_TO (comma-separated)
"""
import os
import smtplib
from email.message import EmailMessage
from pathlib import Path


def send(html_path: Path, xlsx_path: Path, subject: str):
    msg = EmailMessage()
    msg["From"] = os.environ["MAIL_FROM"]
    msg["To"] = os.environ["MAIL_TO"]
    msg["Subject"] = subject
    msg.set_content("The check results are in the HTML version of this email and the attached workbook.")
    msg.add_alternative(Path(html_path).read_text(encoding="utf-8"), subtype="html")
    msg.add_attachment(Path(xlsx_path).read_bytes(), maintype="application",
                       subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       filename=Path(xlsx_path).name)
    with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.environ.get("SMTP_PORT", 587))) as s:
        s.starttls()
        s.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
        s.send_message(msg)
