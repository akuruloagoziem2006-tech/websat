import json
import os
from contextlib import contextmanager
import psycopg2

def connect():
    url = os.environ.get("POSTGRES_URL") or os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("POSTGRES_URL is not set")
    return psycopg2.connect(url)

@contextmanager
def cursor():
    conn = connect()
    try:
        with conn.cursor() as cur:
            yield cur
        conn.commit()
    finally:
        conn.close()

SCHEMA = """
CREATE TABLE IF NOT EXISTS analyses (
    id SERIAL PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    headlines TEXT NOT NULL,
    analysis TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS predictions (
    id SERIAL PRIMARY KEY,
    analysis_id INTEGER REFERENCES analyses(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    trend TEXT,
    forecast TEXT,
    confidence TEXT,
    check_days INTEGER,
    status TEXT NOT NULL DEFAULT 'open',
    verdict_at TIMESTAMPTZ,
    evidence TEXT
);
CREATE TABLE IF NOT EXISTS seen_headlines (
    title TEXT PRIMARY KEY,
    link TEXT,
    first_seen TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""

def init_schema():
    with cursor() as cur:
        cur.execute(SCHEMA)
        cur.execute(PASSES_SCHEMA)

def record_headlines(items):
    new = 0
    with cursor() as cur:
        for title, link in items:
            cur.execute(
                "INSERT INTO seen_headlines (title, link) VALUES (%s, %s) ON CONFLICT (title) DO NOTHING",
                (title, link),
            )
            new += cur.rowcount
    return new

def save_analysis(headlines, analysis):
    with cursor() as cur:
        cur.execute(
            "INSERT INTO analyses (headlines, analysis) VALUES (%s, %s) RETURNING id",
            (json.dumps(headlines), analysis),
        )
        return cur.fetchone()[0]

def save_predictions(analysis_id, preds):
    with cursor() as cur:
        for p in preds:
            cur.execute(
                "INSERT INTO predictions (analysis_id, trend, forecast, confidence, check_days) "
                "VALUES (%s, %s, %s, %s, %s)",
                (analysis_id, p["trend"], p["forecast"], p["confidence"], p["check_days"]),
            )

def list_analyses(limit=10):
    with cursor() as cur:
        cur.execute("SELECT id, created_at, analysis FROM analyses ORDER BY id DESC LIMIT %s", (limit,))
        return [(i, c.isoformat(timespec="seconds"), a) for i, c, a in cur.fetchall()]

def list_predictions(limit=30):
    with cursor() as cur:
        cur.execute(
            "SELECT id, analysis_id, trend, forecast, confidence, check_days, status, COALESCE(evidence, '') "
            "FROM predictions ORDER BY id DESC LIMIT %s",
            (limit,),
        )
        return cur.fetchall()

def due_predictions():
    with cursor() as cur:
        cur.execute(
            "SELECT id, trend, forecast, created_at, created_at + make_interval(days => check_days) AS end_at "
            "FROM predictions WHERE status = 'open' "
            "AND created_at + make_interval(days => check_days) <= now()"
        )
        return cur.fetchall()

def later_headlines(start, end, limit=150):
    with cursor() as cur:
        cur.execute(
            "SELECT title FROM seen_headlines WHERE first_seen > %s AND first_seen <= %s "
            "ORDER BY first_seen LIMIT %s",
            (start, end, limit),
        )
        return cur.fetchall()

def record_verdict(pid, status, evidence):
    with cursor() as cur:
        cur.execute(
            "UPDATE predictions SET status = %s, verdict_at = now(), evidence = %s WHERE id = %s",
            (status, evidence, pid),
        )

def list_due_soon(days=7, limit=30):
    with cursor() as cur:
        cur.execute(
            "SELECT id, analysis_id, trend, forecast, confidence, check_days, status, COALESCE(evidence, ''), "
            "created_at + make_interval(days => check_days) AS end_at "
            "FROM predictions WHERE status = 'open' "
            "AND created_at + make_interval(days => check_days) BETWEEN now() AND now() + make_interval(days => %s) "
            "ORDER BY end_at LIMIT %s",
            (days, limit),
        )
        return cur.fetchall()

def list_comparisons(limit=10):
    with cursor() as cur:
        cur.execute(
            "SELECT r.id, r.created_at, r.analysis, COALESCE(("
            "  SELECT string_agg(t.title, ' | ' ORDER BY t.first_seen)"
            "  FROM (SELECT title, first_seen FROM seen_headlines s"
            "        WHERE s.first_seen > r.created_at"
            "          AND s.first_seen <= COALESCE((SELECT MIN(a.created_at) FROM analyses a"
            "                                        WHERE a.created_at > r.created_at), now())"
            "        ORDER BY s.first_seen LIMIT 20) t"
            "), '') AS later "
            "FROM (SELECT id, created_at, analysis FROM analyses ORDER BY id DESC LIMIT %s) r "
            "ORDER BY r.id DESC",
            (limit,),
        )
        return cur.fetchall()

LEVELS = ("high", "medium", "low")
STATUSES = ("confirmed", "contradicted", "inconclusive", "open")

def list_scorecard():
    counts = {lvl: {s: 0 for s in STATUSES} for lvl in LEVELS}
    with cursor() as cur:
        cur.execute("SELECT confidence, status, COUNT(*) FROM predictions GROUP BY confidence, status")
        for conf, status, n in cur.fetchall():
            lvl = (conf or "").lower()
            if lvl not in counts:
                lvl = "low"
            if status in counts[lvl]:
                counts[lvl][status] += n
    overall = {s: sum(counts[l][s] for l in LEVELS) for s in STATUSES}
    return [("overall", overall)] + [(l, counts[l]) for l in LEVELS]

PASSES_SCHEMA = """
CREATE TABLE IF NOT EXISTS passes (
    id SERIAL PRIMARY KEY,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    source TEXT NOT NULL,
    status TEXT NOT NULL,
    seen INTEGER NOT NULL DEFAULT 0,
    new_items INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS passes_started_idx ON passes (started_at);
"""

def record_pass(source, status, seen, new_items, duration_ms, note=""):
    with cursor() as cur:
        cur.execute(
            "INSERT INTO passes (source, status, seen, new_items, duration_ms, note) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (source, status, seen, new_items, duration_ms, note or ""),
        )

def list_passes(hours=24, limit=300):
    with cursor() as cur:
        cur.execute(
            "SELECT id, started_at, source, status, new_items, duration_ms, note FROM passes "
            "WHERE started_at > now() - make_interval(hours => %s) "
            "ORDER BY started_at DESC LIMIT %s",
            (hours, limit),
        )
        return [
            (i, started.isoformat(timespec="seconds"), src, st, n, ms, note)
            for i, started, src, st, n, ms, note in cur.fetchall()
        ]

def last_analysis_age_hours():
    with cursor() as cur:
        cur.execute("SELECT EXTRACT(EPOCH FROM (now() - MAX(created_at))) / 3600 FROM analyses")
        value = cur.fetchone()[0]
        return float(value) if value is not None else float("inf")
