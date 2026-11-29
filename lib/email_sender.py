import os

import requests

from db import cursor

SITE_URL = os.environ.get("SITE_URL", "https://websat.onrender.com")


def send_email(to, subject, text):
    key = os.environ.get("BREVO_API_KEY")
    if not key:
        raise RuntimeError("BREVO_API_KEY is not set")
    r = requests.post(
        "https://api.brevo.com/v3/smtp/email",
        headers={"api-key": key, "accept": "application/json"},
        json={
            "sender": {"email": os.environ["EMAIL_FROM_ADDRESS"], "name": "WebSat"},
            "to": [{"email": to}],
            "subject": subject,
            "textContent": text,
        },
        timeout=15,
    )
    data = r.json() if r.content else {}
    return r.status_code, {"id": data.get("messageId"), "message": data.get("message")}
def send_confirmation(address):
    with cursor() as cur:
        cur.execute(
            "SELECT unsubscribe_token FROM subscribers "
            "WHERE channel = 'email' AND address = %s AND unsubscribed_at IS NULL",
            (address,),
        )
        row = cur.fetchone()
    if row is None:
        print(f"confirmation skipped: no active email row for {address}")
        return
    try:
        code, data = send_email(
            address,
            "Confirm your WebSat subscription",
            "Confirm your subscription to WebSat's daily analyses:\n\n"
            f"{SITE_URL}/confirm/{row[0]}\n\n"
            "If you didn't ask for this, ignore this email.",
        )
        print(f"confirmation email status {code}: {data}")
    except Exception as e:
        print(f"confirmation email failed: {e}")

