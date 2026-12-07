#!/usr/bin/env python3
"""
updater/send_audit_email.py
============================
Utility script for sending weekly audit reports and feature branch summaries
to salmunk@gmail.com via SMTP.
"""

import os
import sys
import time
import socket
import logging
import smtplib
from datetime import datetime
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

from dotenv import load_dotenv

# Load .env file if available
env_path = os.path.join(os.path.dirname(__file__), "..", ".env")
if os.path.exists(env_path):
    load_dotenv(env_path)
else:
    load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("send-audit-email")

ALERT_EMAIL_TO   = os.environ.get("ALERT_EMAIL_TO",   "salmunk@gmail.com")
ALERT_EMAIL_FROM = (os.environ.get("ALERT_EMAIL_FROM", "salmunk@gmail.com") or "").strip()
ALERT_EMAIL_PASS = "".join((os.environ.get("ALERT_EMAIL_PASS", "") or "").split())

# Default recipient list
DEFAULT_RECIPIENTS = ["salmunk@gmail.com", "me@salmun.net", "salmun@storrsmagic.org"]


def _connect_ipv4_socket(host: str, port: int, timeout: float):
    """Connect preferring IPv4 to avoid IPv6 egress resets inside Docker."""
    infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
    last_err = None
    for family, socktype, proto, _, sockaddr in infos:
        sock = None
        try:
            sock = socket.socket(family, socktype, proto)
            sock.settimeout(timeout)
            sock.connect(sockaddr)
            return sock
        except OSError as exc:
            last_err = exc
            if sock is not None:
                sock.close()
    raise last_err or OSError(f"Could not connect IPv4 to {host}:{port}")


class _IPv4SMTP(smtplib.SMTP):
    def _get_socket(self, host, port, timeout):
        return _connect_ipv4_socket(host, port, timeout)


class _IPv4SMTPSSL(smtplib.SMTP_SSL):
    def _get_socket(self, host, port, timeout):
        sock = _connect_ipv4_socket(host, port, timeout)
        return self.context.wrap_socket(sock, server_hostname=self._host or host)


def _dispatch_smtp(to_list: list, msg_str: str, force_ipv4: bool = False) -> None:
    smtp_cls = _IPv4SMTP if force_ipv4 else smtplib.SMTP
    ssl_cls = _IPv4SMTPSSL if force_ipv4 else smtplib.SMTP_SSL
    try:
        with smtp_cls("smtp.gmail.com", 587, timeout=20) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(ALERT_EMAIL_FROM, ALERT_EMAIL_PASS)
            server.sendmail(ALERT_EMAIL_FROM, to_list, msg_str)
    except Exception as starttls_err:
        logger.warning(f"Port 587 STARTTLS failed ({starttls_err}); retrying over port 465 SMTP_SSL...")
        with ssl_cls("smtp.gmail.com", 465, timeout=20) as server:
            server.ehlo()
            server.login(ALERT_EMAIL_FROM, ALERT_EMAIL_PASS)
            server.sendmail(ALERT_EMAIL_FROM, to_list, msg_str)


def send_audit_email(subject: str, body_text: str, body_html: str = None, recipients: list = None) -> bool:
    """Send audit/report email. Supports multiple recipients."""
    to_list = recipients or DEFAULT_RECIPIENTS
    to_str = ", ".join(to_list)
    logger.info(f"Preparing email to {to_str}: {subject}")
    
    if not ALERT_EMAIL_PASS:
        logger.warning("ALERT_EMAIL_PASS environment variable not set. Email body logged to console instead of SMTP dispatch.")
        logger.info("\n--- EMAIL SUBJECT ---\n" + subject)
        logger.info("\n--- EMAIL BODY ---\n" + body_text)
        return False

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"]    = ALERT_EMAIL_FROM
    msg["To"]      = to_str
    
    msg.attach(MIMEText(body_text, "plain"))
    if body_html:
        msg.attach(MIMEText(body_html, "html"))

    msg_str = msg.as_string()
    backoffs = (0, 3, 8)
    last_err = None
    for attempt, delay in enumerate(backoffs):
        if delay:
            time.sleep(delay)
        try:
            _dispatch_smtp(to_list, msg_str, force_ipv4=(attempt > 0))
            logger.info("✓ Email sent successfully to " + to_str)
            return True
        except Exception as e:
            last_err = e
            logger.warning(f"SMTP attempt {attempt + 1}/{len(backoffs)} failed: {e}")

    logger.error(f"Failed to send email: {last_err}")
    return False

if __name__ == "__main__":
    test_subject = f"[They Own WHAT?] Weekly Audit & System Status - {datetime.utcnow().strftime('%Y-%m-%d')}"
    test_body = "Weekly audit script executed successfully. All systems operational."
    send_audit_email(test_subject, test_body)

