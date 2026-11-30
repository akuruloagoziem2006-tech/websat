import json
import os
import time
from datetime import datetime, timedelta, timezone

import requests
from flask import Blueprint, Response, jsonify, request

from db import cursor

sky_bp = Blueprint("sky", __name__)

TLE_URL = "https://celestrak.org/NORAD/elements/gp.php?GROUP={group}&FORMAT=tle"
TLE_GROUPS = ["stations", "visual", "weather"]
PASS_MAX_SATS = 30
PASS_CAP = 60
MIN_ALT = 10.0
WINDOW_HOURS = 24
STEP_MIN = 1
CACHE_KEY = "sky_passes"

SKY_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>WebSat sky passes</title>
<link rel="stylesheet" href="/site.css">
</head>
<body>
<div class="page">
<header>
  <a class="wordmark" href="/"><span class="planet-mark" aria-hidden="true"></span>WebSat</a>
</header>
<main id="main">
<h1>Sky passes</h1>
<p class="lede" id="meta">Loading…</p>
<div id="list"></div>
</main>
</div>
<script>
const fmt = s => new Date(s).toLocaleString(undefined, {dateStyle: "medium", timeStyle: "short"});
fetch("/api/v1/passes", {cache: "no-store"})
  .then(r => { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
  .then(d => {
    document.getElementById("meta").textContent =
      `Passes above ${d.min_altitude_deg}° in the next ${d.window_hours} hours. Updated ${fmt(d.generated_at)}.`;
    const list = document.getElementById("list");
    if (!d.passes.length) {
      list.textContent = "No passes in the next " + d.window_hours + " hours.";
      return;
    }
    const table = document.createElement("table");
    table.innerHTML = "<thead><tr><th>Satellite</th><th>Start</th><th>End</th><th>Max °</th></tr></thead>";
    const tbody = document.createElement("tbody");
    for (const p of d.passes) {
      const tr = document.createElement("tr");
      for (const v of [p.satellite, fmt(p.start), fmt(p.end), p.max_altitude_deg]) {
        const td = document.createElement("td");
        td.textContent = v;
        tr.append(td);
      }
      tbody.append(tr);
    }
    table.append(tbody);
    list.append(table);
  })
  .catch(e => { document.getElementById("meta").textContent = "Couldn't load passes: " + e.message; });
</script>
</body>
</html>
"""


def ensure_table():
    with cursor() as cur:
        cur.execute(
            "CREATE TABLE IF NOT EXISTS cache_kv ("
            "key TEXT PRIMARY KEY, body TEXT NOT NULL, fetched_at DOUBLE PRECISION NOT NULL)"
        )


def fetch_group(group):
    for attempt in range(1, 4):
        try:
            r = requests.get(TLE_URL.format(group=group), timeout=30)
            r.raise_for_status()
            return r.text
        except requests.RequestException as e:
            print(f"TLE {group} attempt {attempt} failed: {e}", flush=True)
            time.sleep(5 * attempt)
    raise RuntimeError(f"could not fetch TLE group {group}")


def parse_tle(text):
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    out = []
    for i in range(1, len(lines) - 1):
        if lines[i].startswith("1 ") and lines[i + 1].startswith("2 "):
            out.append((lines[i - 1], lines[i], lines[i + 1]))
    return out


def get_satellites(ts):
    from skyfield.api import EarthSatellite
    sats, seen = [], set()
    for group in TLE_GROUPS:
        try:
            text = fetch_group(group)
        except RuntimeError as e:
            print(f"skipping group: {e}", flush=True)
            continue
        for name, l1, l2 in parse_tle(text):
            key = l1[2:7]
            if key in seen:
                continue
            seen.add(key)
            sats.append(EarthSatellite(l1, l2, name, ts))
    return sats


def passes_for(sats, ts, lat, lon, hours, step_min, cap, min_alt=MIN_ALT):
    import numpy as np
    from skyfield.api import wgs84

    observer = wgs84.latlon(lat, lon)
    start = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    n = int(hours * 60 / step_min) + 1
    offsets = [step_min * i for i in range(n)]
    times = ts.from_datetimes([start + timedelta(minutes=m) for m in offsets])
    passes = []

    def emit(sat, alt, i0, f0, i1, f1):
        t0 = start + timedelta(minutes=offsets[i0] + f0 * step_min)
        t1 = start + timedelta(minutes=offsets[i1] + f1 * step_min)
        passes.append({
            "satellite": sat.name,
            "start": t0.isoformat(timespec="minutes"),
            "end": t1.isoformat(timespec="minutes"),
            "max_altitude_deg": round(float(alt[i0:i1 + 1].max()), 1),
        })

    for sat in sats[:PASS_MAX_SATS]:
        alt = np.asarray((sat - observer).at(times).altaz()[0].degrees)
        up = alt >= min_alt
        if not up.any():
            continue
        i_start, f_start = (0, 0.0) if up[0] else (None, 0.0)
        for i in range(n - 1):
            if up[i] == up[i + 1]:
                continue
            frac = float((min_alt - alt[i]) / (alt[i + 1] - alt[i]))
            if up[i + 1]:
                i_start, f_start = i, frac
            elif i_start is not None:
                emit(sat, alt, i_start, f_start, i, frac)
                i_start = None
        if i_start is not None:
            emit(sat, alt, i_start, f_start, n - 1, 0.0)
    passes.sort(key=lambda x: x["start"])
    return passes[:cap]


def compute_passes():
    from skyfield.api import load
    try:
        lat = float(os.environ["OBSERVER_LAT"])
        lon = float(os.environ["OBSERVER_LON"])
    except KeyError as e:
        raise RuntimeError(f"{e.args[0]} is not set") from None
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise RuntimeError(f"observer location out of range: lat={lat}, lon={lon}")
    ts = load.timescale()
    sats = get_satellites(ts)
    if not sats:
        raise RuntimeError("no satellites loaded from CelesTrak")
    passes = passes_for(sats, ts, lat, lon, WINDOW_HOURS, STEP_MIN, PASS_CAP)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="minutes"),
        "observer": {"lat": lat, "lon": lon},
        "window_hours": WINDOW_HOURS,
        "min_altitude_deg": MIN_ALT,
        "satellites_checked": min(len(sats), PASS_MAX_SATS),
        "passes": passes,
    }


def refresh_sky():
    try:
        ensure_table()
        body = json.dumps(compute_passes())
    except Exception as e:
        print(f"sky refresh failed: {e}", flush=True)
        return {"ok": False, "error": str(e)}
    with cursor() as cur:
        cur.execute(
            "INSERT INTO cache_kv (key, body, fetched_at) VALUES (%s, %s, %s) "
            "ON CONFLICT (key) DO UPDATE SET body = EXCLUDED.body, fetched_at = EXCLUDED.fetched_at",
            (CACHE_KEY, body, time.time()),
        )
    return {"ok": True, "passes": len(json.loads(body)["passes"])}


def read_cached():
    ensure_table()
    with cursor() as cur:
        cur.execute("SELECT body FROM cache_kv WHERE key = %s", (CACHE_KEY,))
        row = cur.fetchone()
    return row[0] if row else None


@sky_bp.get("/sky")
def sky_page():
    return Response(SKY_PAGE, mimetype="text/html")


@sky_bp.get("/api/v1/passes")
def passes_route():
    body = read_cached()
    if body is None:
        return jsonify(error={"code": "not_ready", "message": "passes not computed yet"}), 503
    return Response(body, mimetype="application/json")


@sky_bp.get("/api/sky/refresh")
def sky_refresh():
    secret = os.environ.get("CRON_SECRET", "")
    if not secret or request.headers.get("Authorization") != f"Bearer {secret}":
        return jsonify(error="unauthorized"), 401
    return jsonify(refresh_sky())
