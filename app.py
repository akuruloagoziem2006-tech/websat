from pathlib import Path
from flask import send_from_directory
from api.index import app

PUBLIC = Path(__file__).parent / "public"

@app.get("/")
def index():
    return send_from_directory(PUBLIC, "index.html")

@app.get("/predictions.html")
def predictions():
    return send_from_directory(PUBLIC, "predictions.html")

@app.get("/due.html")
def due():
    return send_from_directory(PUBLIC, "due.html")

@app.get("/compare.html")
def compare():
    return send_from_directory(PUBLIC, "compare.html")

@app.get("/render.js")
def render_js():
    return send_from_directory(PUBLIC, "render.js")

@app.get("/client.js")
def client_js():
    return send_from_directory(PUBLIC, "client.js")

@app.get("/site.css")
def site_css():
    return send_from_directory(PUBLIC, "site.css")

@app.get("/scorecard.js")
def scorecard_js():
    return send_from_directory(PUBLIC, "scorecard.js")

@app.get("/sw.js")
def service_worker():
    return send_from_directory(PUBLIC, "sw.js", mimetype="application/javascript")

@app.get("/manifest.webmanifest")
def web_manifest():
    return send_from_directory(PUBLIC, "manifest.webmanifest", mimetype="application/manifest+json")

@app.get("/icon-192.png")
def icon_192():
    return send_from_directory(PUBLIC, "icon-192.png")

@app.get("/icon-512.png")
def icon_512():
    return send_from_directory(PUBLIC, "icon-512.png")

@app.get("/passes.html")
def passes_page():
    return send_from_directory(PUBLIC, "passes.html")
