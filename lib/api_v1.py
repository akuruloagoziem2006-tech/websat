import hashlib
import secrets
from email.utils import format_datetime
from functools import wraps
from xml.sax.saxutils import escape

from flask import Blueprint, Response, jsonify, request

from db import cursor

bp = Blueprint("api_v1", __name__, url_prefix="/api/v1")

STATUSES = ("open", "confirmed", "contradicted", "inconclusive")
CHANNELS = ("email", "telegram", "rss")


def _error(code, message, status):
    return jsonify(error={"code": code, "message": message}), status


def _hash_key(key):
    return hashlib.sha256(key.encode()).hexdigest()


def require_key(write=False):
    """Checks the Bearer key against api_clients. Reads are public, so only writes use this."""
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            auth = request.headers.get("Authorization", "")
            if not auth.startswith("Bearer "):
                return _error("unauthorized", "missing API key", 401)
            with cursor() as cur:
                cur.execute(
                    "SELECT can_write FROM api_clients "
                    "WHERE key_hash = %s AND revoked_at IS NULL",
                    (_hash_key(auth[7:].strip()),),
                )
                row = cur.fetchone()
            if row is None:
                return _error("unauthorized", "invalid API key", 401)
            if write and not row[0]:
                return _error("forbidden", "this key is read-only", 403)
            return fn(*args, **kwargs)
        return wrapper
    return decorator


@bp.get("/analyses")
def list_analyses_route():
    limit = min(request.args.get("limit", 20, type=int), 100)
    before = request.args.get("before", type=int)
    with cursor() as cur:
        cur.execute(
            "SELECT id, created_at, analysis FROM analyses "
            "WHERE (%s::int IS NULL OR id < %s) ORDER BY id DESC LIMIT %s",
            (before, before, limit),
        )
        rows = cur.fetchall()
    data = [{"id": i, "created_at": c.isoformat(), "analysis": a} for i, c, a in rows]
    next_cursor = data[-1]["id"] if len(data) == limit else None
    return jsonify(data=data, next_cursor=next_cursor)


@bp.get("/analyses/<int:analysis_id>")
def get_analysis(analysis_id):
    with cursor() as cur:
        cur.execute("SELECT id, created_at, headlines, analysis FROM analyses WHERE id = %s", (analysis_id,))
        row = cur.fetchone()
        if row is None:
            return _error("not_found", "no such analysis", 404)
        cur.execute(
            "SELECT id, trend, forecast, confidence, check_days, status, evidence "
            "FROM predictions WHERE analysis_id = %s ORDER BY id",
            (analysis_id,),
        )
        preds = cur.fetchall()
    i, c, headlines, analysis = row
    return jsonify(data={
        "id": i,
        "created_at": c.isoformat(),
        "headlines": headlines,
        "analysis": analysis,
        "predictions": [
            {"id": p[0], "trend": p[1], "forecast": p[2], "confidence": p[3],
             "check_days": p[4], "status": p[5], "evidence": p[6]}
            for p in preds
        ],
    })


@bp.get("/predictions")
def list_predictions_route():
    status = request.args.get("status")
    if status and status not in STATUSES:
        return _error("bad_request", f"status must be one of {', '.join(STATUSES)}", 400)
    limit = min(request.args.get("limit", 50, type=int), 200)
    with cursor() as cur:
        cur.execute(
            "SELECT id, analysis_id, created_at, trend, forecast, confidence, "
            "check_days, status, verdict_at, evidence FROM predictions "
            "WHERE (%s::text IS NULL OR status = %s) ORDER BY id DESC LIMIT %s",
            (status, status, limit),
        )
        rows = cur.fetchall()
    data = [
        {"id": r[0], "analysis_id": r[1], "created_at": r[2].isoformat(), "trend": r[3],
         "forecast": r[4], "confidence": r[5], "check_days": r[6], "status": r[7],
         "verdict_at": r[8].isoformat() if r[8] else None, "evidence": r[9]}
        for r in rows
    ]
    return jsonify(data=data)


@bp.get("/feed.xml")
def rss_feed():
    with cursor() as cur:
        cur.execute("SELECT id, created_at, analysis FROM analyses ORDER BY id DESC LIMIT 20")
        rows = cur.fetchall()
    items = []
    for analysis_id, created, analysis in rows:
        items.append(
            "<item>"
            f"<title>WebSat analysis {analysis_id}</title>"
            f"<link>https://websat.onrender.com/analyses/{analysis_id}</link>"
            f"<guid isPermaLink=\"false\">websat-{analysis_id}</guid>"
            f"<pubDate>{format_datetime(created)}</pubDate>"
            f"<description>{escape(analysis[:2000])}</description>"
            "</item>"
        )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0"><channel>'
        "<title>WebSat</title>"
        "<link>https://websat.onrender.com</link>"
        "<description>Daily tech and AI analyses</description>"
        + "".join(items)
        + "</channel></rss>"
    )
    return Response(xml, mimetype="application/rss+xml")


@bp.post("/subscribers")
@require_key(write=True)
def add_subscriber():
    body = request.get_json(silent=True) or {}
    channel = body.get("channel")
    address = (body.get("address") or "").strip()
    if channel not in CHANNELS or not address:
        return _error("bad_request", "channel (email, telegram or rss) and address are required", 400)
    token = secrets.token_urlsafe(32)
    with cursor() as cur:
        cur.execute(
            "INSERT INTO subscribers (channel, address, unsubscribe_token, confirmed_at) "
            "VALUES (%s, %s, %s, CASE WHEN %s = 'email' THEN NULL ELSE now() END) "
            "ON CONFLICT (channel, address) DO UPDATE SET unsubscribed_at = NULL "
            "RETURNING id",
            (channel, address, token, channel),
        )
        subscriber_id = cur.fetchone()[0]
    # The token is not returned here. It's sent to the subscriber in the broadcast's unsubscribe link.
    if channel == "email":
        from email_sender import send_confirmation
        send_confirmation(address)
    return jsonify(data={"id": subscriber_id, "channel": channel}), 201


@bp.post("/unsubscribe/<token>")
def unsubscribe(token):
    with cursor() as cur:
        cur.execute(
            "UPDATE subscribers SET unsubscribed_at = now() "
            "WHERE unsubscribe_token = %s AND unsubscribed_at IS NULL RETURNING id",
            (token,),
        )
        row = cur.fetchone()
    if row is None:
        return _error("not_found", "unknown or already used link", 404)
    return jsonify(data={"unsubscribed": True})
