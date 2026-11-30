import os
import time

import requests

from db import cursor
from email_sender import send_email, SITE_URL

MAX_ATTEMPTS = 5
TELEGRAM_LIMIT = 4000


def _render(analysis_id, text):
    header = f"WebSat analysis #{analysis_id}\n\n"
    footer = f"\n\nFull feed: {SITE_URL}/api/v1/feed.xml"
    room = TELEGRAM_LIMIT - len(header) - len(footer)
    body = text.strip()
    if len(body) > room:
        body = body[: room - 1].rstrip() + "…"
    return header + body + footer


def queue_new_analyses():
    with cursor() as cur:
        cur.execute(
            "SELECT a.id, a.analysis, a.created_at > now() - make_interval(days => 2) "
            "FROM analyses a "
            "WHERE NOT EXISTS (SELECT 1 FROM broadcasts b "
            "                  WHERE b.analysis_id = a.id AND b.kind = 'analysis') "
            "ORDER BY a.id"
        )
        pending = cur.fetchall()

    queued = 0
    for analysis_id, text, is_recent in pending:
        with cursor() as cur:
            cur.execute(
                "INSERT INTO broadcasts (kind, analysis_id, subject, body) "
                "VALUES ('analysis', %s, %s, %s) RETURNING id",
                (analysis_id, f"WebSat analysis #{analysis_id}", _render(analysis_id, text)),
            )
            broadcast_id = cur.fetchone()[0]
            if is_recent:
                cur.execute(
                    "INSERT INTO outgoing_messages (broadcast_id, subscriber_id) "
                    "SELECT %s, id FROM subscribers "
                    "WHERE channel IN ('telegram', 'email') AND confirmed_at IS NOT NULL "
                    "AND unsubscribed_at IS NULL "
                    "ON CONFLICT (broadcast_id, subscriber_id) DO NOTHING",
                    (broadcast_id,),
                )
                queued += cur.rowcount
    return queued


def _send_telegram(chat_id, text):
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not set")
    r = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
        timeout=15,
    )
    return r.status_code, (r.json() if r.content else {})


def _deliver(channel, address, token, subject, body):
    if channel == "telegram":
        code, data = _send_telegram(address, body)
        if code == 200 and data.get("ok"):
            return {"ok": True, "provider_id": str(data["result"]["message_id"])}
        desc = data.get("description", f"HTTP {code}")
        return {
            "ok": False,
            "error": desc,
            "blocked": code == 403 or "chat not found" in desc.lower(),
            "retry_after": data.get("parameters", {}).get("retry_after"),
        }

    text = f"{body}\n\n---\nUnsubscribe: {SITE_URL}/unsubscribe/{token}"
    try:
        code, data = send_email(address, subject, text)
    except Exception as e:
        return {"ok": False, "error": str(e), "blocked": False, "retry_after": None}
        if code in (200, 201):
            return {"ok": True, "provider_id": data.get("id")}
    return {
        "ok": False,
        "error": str(data.get("message", f"HTTP {code}"))[:500],
        "blocked": code == 422,  # invalid address: stop mailing it
        "retry_after": None,
    }


def _mark(outgoing_id, status, attempts, error=None, provider_id=None):
    with cursor() as cur:
        cur.execute(
            "UPDATE outgoing_messages SET status = %s, attempts = %s, last_error = %s, "
            "provider_id = %s, sent_at = CASE WHEN %s = 'sent' THEN now() ELSE sent_at END "
            "WHERE id = %s",
            (status, attempts, error, provider_id, status, outgoing_id),
        )


def _unsubscribe(subscriber_id):
    with cursor() as cur:
        cur.execute("UPDATE subscribers SET unsubscribed_at = now() WHERE id = %s", (subscriber_id,))


def send_pending(limit=50):
    with cursor() as cur:
        cur.execute(
            "SELECT o.id, o.attempts, o.subscriber_id, s.channel, s.address, "
            "s.unsubscribe_token, b.subject, b.body "
            "FROM outgoing_messages o "
            "JOIN subscribers s ON s.id = o.subscriber_id "
            "JOIN broadcasts b ON b.id = o.broadcast_id "
            "WHERE o.status = 'pending' AND o.attempts < %s "
            "AND s.unsubscribed_at IS NULL "
            "ORDER BY o.id LIMIT %s",
            (MAX_ATTEMPTS, limit),
        )
        rows = cur.fetchall()

    stats = {"sent": 0, "failed": 0, "retry": 0}
    for outgoing_id, attempts, subscriber_id, channel, address, token, subject, body in rows:
        attempts += 1
        r = _deliver(channel, address, token, subject, body)
        if r["ok"]:
            _mark(outgoing_id, "sent", attempts, provider_id=r.get("provider_id"))
            stats["sent"] += 1
        elif r["blocked"]:
            _unsubscribe(subscriber_id)
            _mark(outgoing_id, "failed", attempts, error=r["error"])
            stats["failed"] += 1
        elif r["retry_after"]:
            time.sleep(min(r["retry_after"], 60))
            _mark(outgoing_id, "pending", attempts, error="rate limited")
            stats["retry"] += 1
        else:
            final = attempts >= MAX_ATTEMPTS
            _mark(outgoing_id, "failed" if final else "pending", attempts, error=r["error"])
            stats["failed" if final else "retry"] += 1
        time.sleep(0.2)
    return stats


def delivery_summary(hours=24):
    with cursor() as cur:
        cur.execute(
            "SELECT s.channel, o.status, COUNT(*) FROM outgoing_messages o "
            "JOIN subscribers s ON s.id = o.subscriber_id "
            "WHERE o.created_at > now() - make_interval(hours => %s) "
            "GROUP BY s.channel, o.status ORDER BY s.channel, o.status",
            (hours,),
        )
        rows = cur.fetchall()
        cur.execute(
            "SELECT s.channel, o.last_error, COUNT(*) FROM outgoing_messages o "
            "JOIN subscribers s ON s.id = o.subscriber_id "
            "WHERE o.status = 'failed' AND o.created_at > now() - make_interval(hours => %s) "
            "GROUP BY s.channel, o.last_error ORDER BY COUNT(*) DESC LIMIT 5",
            (hours,),
        )
        errors = cur.fetchall()
    by_channel = {}
    for channel, status, n in rows:
        by_channel.setdefault(channel, {})[status] = n
    return {
        "last_hours": hours,
        "by_channel": by_channel,
        "top_errors": [{"channel": c, "error": e, "count": n} for c, e, n in errors],
    }


def run():
    queued = queue_new_analyses()
    result = {"queued": queued, **send_pending()}
    result["delivery"] = delivery_summary()
    print(f"broadcast run: {result}")
    return result
