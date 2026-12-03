"""PayPal payment -> signed 18-digit Pro code + receipt. No database needed."""
import hashlib
import hmac
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

import requests
from flask import Blueprint, jsonify, request, send_file

bp = Blueprint("paypal_pro", __name__)
DAYS = 30
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


class PaymentConfigurationError(Exception):
    pass


class PayPalProviderError(Exception):
    pass


def _env(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise PaymentConfigurationError(f"{name} is not set")
    return value


def _price():
    try:
        amount = Decimal(_env("PRO_PRICE_USD"))
        if not amount.is_finite() or amount <= 0:
            raise ValueError
        cents = amount.quantize(Decimal("0.01"))
        if cents != amount:
            raise ValueError
    except (InvalidOperation, ValueError) as exc:
        raise PaymentConfigurationError(
            "PRO_PRICE_USD must be a positive USD amount with at most two decimal places"
        ) from exc
    return format(cents, "f")


def _payment_config():
    client_id = _env("PAYPAL_CLIENT_ID")
    _env("PAYPAL_SECRET")
    _env("PRO_CODE_SECRET")
    return client_id, _price()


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
    if not isinstance(code, str) or len(code) != 18 or not (code.isascii() and code.isdigit()):
        return None
    if not hmac.compare_digest(code[8:], _sign(code[:8])):
        return None
    expires = EPOCH + timedelta(days=int(code[:5]) + 1)
    return expires if expires > datetime.now(timezone.utc) else None


def _paypal(method, path, body=None):
    live = os.environ.get("PAYPAL_MODE") == "live"
    base = "https://api-m.paypal.com" if live else "https://api-m.sandbox.paypal.com"
    try:
        token = requests.post(
            f"{base}/v1/oauth2/token", data={"grant_type": "client_credentials"},
            auth=(_env("PAYPAL_CLIENT_ID"), _env("PAYPAL_SECRET")), timeout=15)
        token.raise_for_status()
        token_data = token.json()
        access_token = token_data.get("access_token") if isinstance(token_data, dict) else None
        if not isinstance(access_token, str) or not access_token:
            raise ValueError("PayPal returned no access token")
        return requests.request(
            method, base + path, json=body, timeout=15,
            headers={"Authorization": f"Bearer {access_token}"})
    except (requests.RequestException, ValueError, KeyError) as exc:
        raise PayPalProviderError("PayPal is temporarily unavailable") from exc


def _service_error(exc):
    if isinstance(exc, PaymentConfigurationError):
        return jsonify(error="PayPal checkout is not available right now. Please try again later."), 503
    return jsonify(error="Could not reach PayPal. Please try again."), 502


def _request_body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


@bp.get("/app")
def page():
    return send_file(os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html"))


@bp.get("/api/paypal/config")
def config():
    try:
        price = _price()
        _env("PRO_CODE_SECRET")
    except PaymentConfigurationError as exc:
        return _service_error(exc)
    client_id = os.environ.get("PAYPAL_CLIENT_ID", "").strip()
    paypal_enabled = bool(client_id and os.environ.get("PAYPAL_SECRET", "").strip())
    return jsonify(clientId=client_id, price=price, paypalEnabled=paypal_enabled)


@bp.post("/api/paypal/order")
def order():
    try:
        _, price = _payment_config()
        res = _paypal("POST", "/v2/checkout/orders", {
            "intent": "CAPTURE",
            "purchase_units": [{
                "description": "EcoThread Pro - 30 days",
                "custom_id": "ecothread-pro",
                "amount": {"currency_code": "USD", "value": price},
            }],
        })
    except (PaymentConfigurationError, PayPalProviderError) as exc:
        return _service_error(exc)
    if not res.ok:
        return jsonify(error="Could not start PayPal checkout. Please try again."), 502
    try:
        data = res.json()
    except ValueError:
        return jsonify(error="PayPal returned an invalid checkout response. Please try again."), 502
    order_id = data.get("id") if isinstance(data, dict) else None
    if not isinstance(order_id, str) or not (order_id.isascii() and order_id.isalnum()):
        return jsonify(error="PayPal returned an invalid checkout response. Please try again."), 502
    return jsonify(id=order_id)


@bp.post("/api/paypal/capture")
def capture():
    order_id = _request_body().get("orderID")
    if not isinstance(order_id, str) or not (order_id.isascii() and order_id.isalnum()):
        return jsonify(error="Bad order ID"), 400
    path = f"/v2/checkout/orders/{order_id}"
    try:
        _payment_config()
        res = _paypal("POST", path + "/capture", {})
        if res.status_code == 422:  # already captured: read it back (same code again)
            res = _paypal("GET", path)
    except (PaymentConfigurationError, PayPalProviderError) as exc:
        return _service_error(exc)
    if not res.ok:
        if res.status_code in {400, 404, 409, 422}:
            return jsonify(
                error="PayPal has not confirmed this payment. If you were charged, retry activation."
            ), 402
        return jsonify(error="Could not confirm payment with PayPal. Please retry activation."), 502
    try:
        data = res.json()
        unit = data["purchase_units"][0]
        paid = unit["payments"]["captures"][0]
        amount = paid["amount"]
        ok = (data["status"] == "COMPLETED" and paid["status"] == "COMPLETED"
              and amount["currency_code"] == "USD"
              and Decimal(str(amount["value"])) == Decimal(_price())
              and paid.get("custom_id", unit.get("custom_id")) == "ecothread-pro")
        if not ok:
            return jsonify(error="Payment is not completed"), 402
        create_time = paid["create_time"]
        transaction_id = paid["id"]
        if not isinstance(create_time, str) or not isinstance(transaction_id, str):
            raise ValueError("Missing capture time")
        paid_at = datetime.fromisoformat(create_time.replace("Z", "+00:00"))
        if paid_at.tzinfo is None or paid_at.utcoffset() is None:
            raise ValueError("Capture time must include a timezone")
        paid_at = paid_at.astimezone(timezone.utc)
    except (KeyError, IndexError, TypeError, ValueError, InvalidOperation):
        return jsonify(error="Payment is not completed"), 402
    code = make_code(order_id, paid_at)
    expires = check_code(code)
    if not expires:
        return jsonify(error="This payment's 30 days have ended"), 410
    return jsonify(code=code, expiresAt=int(expires.timestamp() * 1000),
                   receipt={"orderId": order_id, "transactionId": transaction_id,
                            "amount": f"{amount['value']} USD", "paidAt": paid["create_time"]})


@bp.post("/api/verify")
def verify():
    code = _request_body().get("code")
    try:
        expires = check_code(code)
    except PaymentConfigurationError as exc:
        return _service_error(exc)
    if not expires:
        return jsonify(error="Invalid or expired code"), 400
    return jsonify(expiresAt=int(expires.timestamp() * 1000))


if __name__ == "__main__":  # make a code by hand for an Aani/Botim payer
    reference = input("Payment reference: ").strip()
    print(make_code(reference, datetime.now(timezone.utc)))
