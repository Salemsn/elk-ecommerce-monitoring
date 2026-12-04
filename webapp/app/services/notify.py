"""Envoi des notifications d'alerte (SCRUM-57) : webhook Discord / Slack et e-mail SMTP.

Chaque canal est facultatif : s'il n'est pas configuré, il est simplement ignoré.
Une erreur d'envoi n'empêche jamais l'alerte d'être enregistrée.
"""
import json
import smtplib
import urllib.request
from email.message import EmailMessage

from flask import current_app

SEVERITY_ICON = {"info": "🔵", "warning": "🟠", "critical": "🔴"}


def format_message(alert):
    icon = SEVERITY_ICON.get(alert.get("severity"), "⚠️")
    base = current_app.config.get("APP_PUBLIC_URL", "http://localhost:8000").rstrip("/")
    return (f"{icon} [{alert['severity'].upper()}] {alert['rule_name']}\n"
            f"{alert['message']}\n"
            f"Voir les logs : {base}{alert.get('link', '/logs')}")


def send_webhook(url, text):
    # « content » est lu par Discord, « text » par Slack : on envoie les deux.
    body = json.dumps({"content": text, "text": text}).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json",
                                                          "User-Agent": "elk-ecommerce-monitoring"})
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.status


def send_email(to, subject, text):
    cfg = current_app.config
    msg = EmailMessage()
    msg["From"] = cfg["SMTP_FROM"]
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(text)
    with smtplib.SMTP(cfg["SMTP_HOST"], cfg["SMTP_PORT"], timeout=10) as smtp:
        if cfg["SMTP_TLS"]:
            smtp.starttls()
        if cfg["SMTP_USER"]:
            smtp.login(cfg["SMTP_USER"], cfg["SMTP_PASSWORD"])
        smtp.send_message(msg)


def notify(alert, rule):
    """Envoie l'alerte sur les canaux de la règle. Renvoie le résultat par canal."""
    text = format_message(alert)
    results = []
    webhook = rule.get("webhook_url") or current_app.config.get("ALERT_WEBHOOK_URL")
    if webhook:
        try:
            results.append({"channel": "webhook", "ok": True, "detail": f"HTTP {send_webhook(webhook, text)}"})
        except Exception as exc:  # réseau, URL invalide…
            results.append({"channel": "webhook", "ok": False, "detail": str(exc)[:200]})
    email = rule.get("email") or current_app.config.get("ALERT_EMAIL_TO")
    if email:
        if not current_app.config.get("SMTP_HOST"):
            results.append({"channel": "email", "ok": False, "detail": "SMTP non configuré (SMTP_HOST vide)"})
        else:
            try:
                send_email(email, f"[{alert['severity'].upper()}] {alert['rule_name']}", text)
                results.append({"channel": "email", "ok": True, "detail": email})
            except Exception as exc:
                results.append({"channel": "email", "ok": False, "detail": str(exc)[:200]})
    current_app.logger.warning("ALERTE %s", text.replace("\n", " | "))
    return results
