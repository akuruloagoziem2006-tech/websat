import os
import time

import requests

from db import cursor

SITE_URL = "https://websat.onrender.com"
MAX_ATTEMPTS = 5
TELEGRAM_LIMIT = 4000
FAN_OUT_WINDOW = "2 days"  # only analyses this recent go to subscribers


def _render(analysis_id, text):
    header = f"WebSat analysis #{analysis_id}\n\n"
    footer = f"\n\nFull feed: {SITE_URL}/api/v1/feed.xml"
    room = TELEGRAM_LIMIT - len(header) - len(footer)
    body = text.strip()
    if len(body) > room:
        body = body[: room - 1].rstrip() + "…"
    return header + body + footer


def queue_new_analyses():
    """Create a broadcast for every analysis that doesn't have one, and fan it out to
    Telegram subscribers. Old analyses get a broadcast row but no messages, so a
    first run doesn't send the whole history."""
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
                    "WHERE channel = 'telegram' AND confirmed_at IS NOT NULL "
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
    data = r.json() if r.content else {}
    return r.status_code, data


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
        cur.execute(
            "UPDATE subscribers SET unsubscribed_at = now() WHERE id = %s",
            (subscriber_id,),
        )


def send_pending(limit=50):
    with cursor() as cur:
        cur.execute(
            "SELECT o.id, o.attempts, o.subscriber_id, s.address, b.body "
            "FROM outgoing_messages o "
            "JOIN subscribers s ON s.id = o.subscriber_id "
            "JOIN broadcasts b ON b.id = o.broadcast_id "
            "WHERE o.status = 'pending' AND o.attempts < %s "
            "AND s.channel = 'telegram' AND s.unsubscribed_at IS NULL "
            "ORDER BY o.id LIMIT %s",
            (MAX_ATTEMPTS, limit),
        )
        rows = cur.fetchall()

    stats = {"sent": 0, "failed": 0, "retry": 0}
    for outgoing_id, attempts, subscriber_id, chat_id, body in rows:
        attempts += 1
        status_code, data = _send_telegram(chat_id, body)

        if status_code == 200 and data.get("ok"):
            _mark(outgoing_id, "sent", attempts, provider_id=str(data["result"]["message_id"]))
            stats["sent"] += 1

        elif status_code == 429:
            wait = data.get("parameters", {}).get("retry_after", 5)
            time.sleep(min(wait, 60))
            _mark(outgoing_id, "pending", attempts, error="rate limited")
            stats["retry"] += 1

        elif status_code == 403 or "chat not found" in str(data.get("description", "")).lower():
            # User blocked the bot or deleted the chat: stop messaging them.
            _unsubscribe(subscriber_id)
            _mark(outgoing_id, "failed", attempts, error=data.get("description", "blocked"))
            stats["failed"] += 1

        else:
            error = data.get("description", f"HTTP {status_code}")
            final = attempts >= MAX_ATTEMPTS
            _mark(outgoing_id, "failed" if final else "pending", attempts, error=error)
            stats["failed" if final else "retry"] += 1

        time.sleep(0.05)  # stay well under Telegram's rate limit
    return stats


def run():
    queued = queue_new_analyses()
    return {"queued": queued, **send_pending()}


if __name__ == "__main__":
    print(run())
