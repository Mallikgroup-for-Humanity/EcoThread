"""PayPal payment -> signed 18-digit Pro code + receipt. No database needed."""
import hashlib
import hmac
import os
from datetime import datetime, timedelta, timezone

import requests
from flask import Blueprint, jsonify, request, send_file

bp = Blueprint("paypal_pro", __name__)
DAYS = 30
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _env(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"{name} is not set")
    return value


def _sign(body):
    secret = _env("PRO_CODE_SECRET").encode()
    digest = hmac.new(secret, body.encode(), hashlib.sha256).digest()
    return f"{int.from_bytes(digest, 'big') % 10**10:010d}"


def make_code(order_id, paid_at):
    """5 digits expiry day + 3 digits order tag + 10 digits signature."""
    day = (paid_at + timedelta(days=DAYS) - EPOCH).days
    tag = int(hashlib.sha256(order_id.encode()).hexdigest(), 16) % 1000
    body = f"{day:05d}{tag:03d}"
    return body + _sign(body)


def check_code(code):
    """Return the expiry time of a valid, unexpired code, else None."""
    if len(code) != 18 or not (code.isascii() and code.isdigit()):
        return None
    if not hmac.compare_digest(code[8:], _sign(code[:8])):
        return None
    expires = EPOCH + timedelta(days=int(code[:5]) + 1)
    return expires if expires > datetime.now(timezone.utc) else None


def _paypal(method, path, body=None):
    live = os.environ.get("PAYPAL_MODE") == "live"
    base = "https://api-m.paypal.com" if live else "https://api-m.sandbox.paypal.com"
    token = requests.post(
        f"{base}/v1/oauth2/token", data={"grant_type": "client_credentials"},
        auth=(_env("PAYPAL_CLIENT_ID"), _env("PAYPAL_SECRET")), timeout=15)
    token.raise_for_status()
    return requests.request(
        method, base + path, json=body, timeout=15,
        headers={"Authorization": f"Bearer {token.json()['access_token']}"})


@bp.get("/app")
def page():
    return send_file(os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html"))


@bp.get("/api/paypal/config")
def config():
    return jsonify(clientId=_env("PAYPAL_CLIENT_ID"), price=_env("PRO_PRICE_USD"))


@bp.post("/api/paypal/order")
def order():
    res = _paypal("POST", "/v2/checkout/orders", {
        "intent": "CAPTURE",
        "purchase_units": [{
            "description": "EcoThread Pro - 30 days",
            "custom_id": "ecothread-pro",
            "amount": {"currency_code": "USD", "value": _env("PRO_PRICE_USD")},
        }],
    })
    res.raise_for_status()
    return jsonify(id=res.json()["id"])


@bp.post("/api/paypal/capture")
def capture():
    order_id = str((request.get_json(silent=True) or {}).get("orderID", ""))
    if not (order_id.isascii() and order_id.isalnum()):
        return jsonify(error="Bad order ID"), 400
    path = f"/v2/checkout/orders/{order_id}"
    res = _paypal("POST", path + "/capture", {})
    if res.status_code == 422:  # already captured: read it back (same code again)
        res = _paypal("GET", path)
    if not res.ok:
        return jsonify(error="PayPal did not confirm the payment"), 402
    try:
        data = res.json()
        unit = data["purchase_units"][0]
        paid = unit["payments"]["captures"][0]
        amount = paid["amount"]
        ok = (data["status"] == "COMPLETED" and paid["status"] == "COMPLETED"
              and amount["currency_code"] == "USD"
              and float(amount["value"]) == float(_env("PRO_PRICE_USD"))
              and paid.get("custom_id", unit.get("custom_id")) == "ecothread-pro")
        paid_at = datetime.fromisoformat(paid["create_time"].replace("Z", "+00:00"))
    except (KeyError, IndexError, ValueError):
        ok = False
    if not ok:
        return jsonify(error="Payment is not completed"), 402
    code = make_code(order_id, paid_at)
    expires = check_code(code)
    if not expires:
        return jsonify(error="This payment's 30 days have ended"), 410
    return jsonify(code=code, expiresAt=int(expires.timestamp() * 1000),
                   receipt={"orderId": order_id, "transactionId": paid["id"],
                            "amount": f"{amount['value']} USD", "paidAt": paid["create_time"]})


@bp.post("/api/verify")
def verify():
    expires = check_code(str((request.get_json(silent=True) or {}).get("code", "")))
    if not expires:
        return jsonify(error="Invalid or expired code"), 400
    return jsonify(expiresAt=int(expires.timestamp() * 1000))


if __name__ == "__main__":  # make a code by hand for an Aani/Botim payer
    reference = input("Payment reference: ").strip()
    print(make_code(reference, datetime.now(timezone.utc)))
