import html
import os
import secrets

import requests
from flask import Blueprint, request

from db import cursor

pages_bp = Blueprint("pages", __name__)
SITE_URL = os.environ.get("SITE_URL", "https://websat.onrender.com")


def esc(value):
    return html.escape("" if value is None else str(value))


def _page(title, body):
    return (
        "<!doctype html><html lang=en><meta charset=utf-8>"
        "<meta name=viewport content='width=device-width,initial-scale=1'>"
        f"<title>{esc(title)}</title>"
        "<style>body{font-family:system-ui,sans-serif;max-width:720px;margin:2rem auto;"
        "padding:0 1rem;line-height:1.5}.analysis{white-space:pre-wrap}"
        ".meta{color:#666}button{padding:.6rem 1rem;font-size:1rem}</style>"
        f"<h1>{esc(title)}</h1>{body}"
    )


@pages_bp.get("/analyses/<int:analysis_id>")
def analysis_page(analysis_id):
    with cursor() as cur:
        cur.execute("SELECT created_at, analysis FROM analyses WHERE id = %s", (analysis_id,))
        row = cur.fetchone()
        if row is None:
            return _page("Not found", "<p>No analysis with that number.</p>"), 404
        cur.execute(
            "SELECT trend, forecast, confidence, status, evidence "
            "FROM predictions WHERE analysis_id = %s ORDER BY id",
            (analysis_id,),
        )
        preds = cur.fetchall()
    created, analysis = row
    items = "".join(
        f"<li><strong>{esc(t)}</strong> ({esc(c)} confidence, {esc(s)}): {esc(fc)}"
        + (f"<br><em>{esc(e)}</em>" if e else "")
        + "</li>"
        for t, fc, c, s, e in preds
    )
    body = (
        f"<p class=meta>{created:%Y-%m-%d %H:%M} UTC</p>"
        f"<div class=analysis>{esc(analysis)}</div>"
        f"<h2>Predictions</h2><ul>{items or '<li>None yet.</li>'}</ul>"
    )
    return _page(f"WebSat analysis #{analysis_id}", body)


@pages_bp.get("/confirm/<token>")
def confirm(token):
    with cursor() as cur:
        cur.execute(
            "UPDATE subscribers SET confirmed_at = now() "
            "WHERE unsubscribe_token = %s AND channel = 'email' "
            "AND unsubscribed_at IS NULL AND confirmed_at IS NULL RETURNING id",
            (token,),
        )
        done = cur.fetchone() is not None
    msg = "Thanks, you're subscribed to WebSat analyses." if done else "This link is invalid or already used."
    return _page("Subscription", f"<p>{msg}</p>")


@pages_bp.route("/unsubscribe/<token>", methods=["GET", "POST"])
def unsubscribe(token):
    if request.method == "POST":
        with cursor() as cur:
            cur.execute(
                "UPDATE subscribers SET unsubscribed_at = now() "
                "WHERE unsubscribe_token = %s AND unsubscribed_at IS NULL RETURNING id",
                (token,),
            )
            done = cur.fetchone() is not None
        msg = "You've been unsubscribed." if done else "This link is invalid or already used."
        return _page("Unsubscribe", f"<p>{msg}</p>")
    return _page("Unsubscribe", f"<form method=post action='/unsubscribe/{esc(token)}'><button>Unsubscribe</button></form>")


def _reply(chat_id, text):
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if token:
        requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": text},
            timeout=10,
        )


def _subscribe_telegram(chat_id):
    with cursor() as cur:
        cur.execute(
            "INSERT INTO subscribers (channel, address, unsubscribe_token, confirmed_at) "
            "VALUES ('telegram', %s, %s, now()) "
            "ON CONFLICT (channel, address) DO UPDATE "
            "SET unsubscribed_at = NULL, confirmed_at = COALESCE(subscribers.confirmed_at, now())",
            (str(chat_id), secrets.token_urlsafe(32)),
        )


def _unsubscribe_telegram(chat_id):
    with cursor() as cur:
        cur.execute(
            "UPDATE subscribers SET unsubscribed_at = now() "
            "WHERE channel = 'telegram' AND address = %s AND unsubscribed_at IS NULL",
            (str(chat_id),),
        )


@pages_bp.post("/telegram/webhook")
def telegram_webhook():
    expected = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "")
    if not expected or request.headers.get("X-Telegram-Bot-Api-Secret-Token") != expected:
        return "", 403
    msg = (request.get_json(silent=True) or {}).get("message") or {}
    text = (msg.get("text") or "").strip().lower()
    chat_id = (msg.get("chat") or {}).get("id")
    if chat_id is None or not text.startswith("/"):
        return "", 200
    command = text.split()[0].split("@")[0]
    if command == "/start":
        _subscribe_telegram(chat_id)
        _reply(chat_id, "You're subscribed to WebSat analyses. Send /stop any time to unsubscribe.")
    elif command == "/stop":
        _unsubscribe_telegram(chat_id)
        _reply(chat_id, "You're unsubscribed. Send /start to subscribe again.")
    return "", 200

@pages_bp.get("/subscribers")
def subscriber_count():
    with cursor() as cur:
        cur.execute(
            "SELECT channel, COUNT(*) FILTER (WHERE confirmed_at IS NOT NULL AND unsubscribed_at IS NULL) "
            "FROM subscribers GROUP BY channel ORDER BY channel"
        )
        rows = cur.fetchall()
    items = "".join(f"<li>{esc(c)}: {n}</li>" for c, n in rows) or "<li>None yet.</li>"
    return _page("Subscribers", f"<p>Active subscribers:</p><ul>{items}</ul>")
SUBSCRIBE_FORM = """
<form method=post action='/subscribe'>
<label>Email<br><input type=email name=email required maxlength=254 style='width:100%;max-width:360px;padding:.6rem;font-size:1rem'></label>
<p style='position:absolute;left:-10000px' aria-hidden=true><label>Leave this empty<input name=website tabindex=-1 autocomplete=off></label></p>
<p><button type=submit>Subscribe</button></p>
</form>
<p class=meta>You'll get a confirmation email. Click the link in it to finish subscribing. You can unsubscribe any time from the email footer.</p>
"""

@pages_bp.get("/subscribe")
def subscribe_form():
    return _page("Subscribe to WebSat", "<p>Get each daily analysis by email.</p>" + SUBSCRIBE_FORM)

@pages_bp.post("/subscribe")
def subscribe_submit():
    import re
    from email_sender import send_confirmation
    email = (request.form.get("email") or "").strip().lower()
    if request.form.get("website"):  # honeypot: bots fill in this hidden field
        return _page("Subscribe to WebSat", "<p>Thanks. Check your inbox to confirm.</p>")
    if len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        return _page("Subscribe to WebSat", "<p>That doesn't look like a valid email address.</p>" + SUBSCRIBE_FORM), 400
    with cursor() as cur:
        cur.execute(
            "INSERT INTO subscribers (channel, address, unsubscribe_token) "
            "VALUES ('email', %s, %s) "
            "ON CONFLICT (channel, address) DO UPDATE SET unsubscribed_at = NULL "
            "RETURNING confirmed_at IS NOT NULL",
            (email, secrets.token_urlsafe(32)),
        )
        already_confirmed = cur.fetchone()[0]
    if not already_confirmed:
        send_confirmation(email)
    return _page("Subscribe to WebSat", "<p>Thanks. Check your inbox for a confirmation link.</p>")
