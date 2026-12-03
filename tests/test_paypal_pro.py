"""Tests for PayPal Pro checkout and activation."""

import os
import sys
import unittest
from datetime import datetime, timezone
from unittest.mock import call, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import paypal_pro
from api.index import app


class PayPalResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self.ok = status_code < 400
        self.payload = payload

    def json(self):
        return self.payload


def completed_order(amount="9.00", custom_id="ecothread-pro"):
    created = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    return {
        "status": "COMPLETED",
        "purchase_units": [{
            "custom_id": custom_id,
            "payments": {"captures": [{
                "id": "CAPTURE123",
                "status": "COMPLETED",
                "amount": {"currency_code": "USD", "value": amount},
                "create_time": created,
            }]},
        }],
    }


class PayPalProTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {
            "PAYPAL_CLIENT_ID": "test-client",
            "PAYPAL_SECRET": "test-secret",
            "PRO_CODE_SECRET": "test-code-secret",
            "PRO_PRICE_USD": "9",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        self.client = app.test_client()

    def test_config_reports_formatted_price(self):
        response = self.client.get("/api/paypal/config")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {
            "clientId": "test-client",
            "price": "9.00",
            "paypalEnabled": True,
        })

    def test_manual_payment_price_remains_available_without_paypal_credentials(self):
        os.environ.pop("PAYPAL_CLIENT_ID")
        os.environ.pop("PAYPAL_SECRET")

        response = self.client.get("/api/paypal/config")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {
            "clientId": "",
            "price": "9.00",
            "paypalEnabled": False,
        })

    def test_invalid_price_disables_checkout(self):
        os.environ["PRO_PRICE_USD"] = "NaN"

        response = self.client.get("/api/paypal/config")

        self.assertEqual(response.status_code, 503)
        self.assertIn("not available", response.get_json()["error"])

    def test_order_uses_server_configured_price(self):
        with patch("paypal_pro._paypal", return_value=PayPalResponse(201, {"id": "ORDER123"})) as request:
            response = self.client.post("/api/paypal/order", json={"amount": "0.01"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"id": "ORDER123"})
        body = request.call_args.args[2]
        self.assertEqual(body["purchase_units"][0]["amount"], {
            "currency_code": "USD",
            "value": "9.00",
        })

    def test_capture_activates_and_returns_receipt(self):
        with patch("paypal_pro._paypal", return_value=PayPalResponse(201, completed_order())):
            response = self.client.post("/api/paypal/capture", json={"orderID": "ORDER123"})

        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(len(data["code"]), 18)
        self.assertIsNotNone(paypal_pro.check_code(data["code"]))
        self.assertEqual(data["receipt"]["orderId"], "ORDER123")
        self.assertEqual(data["receipt"]["transactionId"], "CAPTURE123")

    def test_capture_retries_already_captured_order_by_reading_it(self):
        path = "/v2/checkout/orders/ORDER123"
        with patch(
            "paypal_pro._paypal",
            side_effect=[
                PayPalResponse(422, {"name": "UNPROCESSABLE_ENTITY"}),
                PayPalResponse(200, completed_order()),
            ],
        ) as request:
            response = self.client.post("/api/paypal/capture", json={"orderID": "ORDER123"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            request.call_args_list,
            [call("POST", path + "/capture", {}), call("GET", path)],
        )

    def test_capture_rejects_wrong_amount_and_malformed_order_ids(self):
        with patch("paypal_pro._paypal", return_value=PayPalResponse(201, completed_order("8.99"))):
            response = self.client.post("/api/paypal/capture", json={"orderID": "ORDER123"})

        self.assertEqual(response.status_code, 402)
        self.assertEqual(
            self.client.post("/api/paypal/capture", json={"orderID": "../ORDER"}).status_code,
            400,
        )
        self.assertEqual(self.client.post("/api/paypal/capture", json=[]).status_code, 400)

    def test_provider_errors_are_retryable_and_user_facing(self):
        with patch("paypal_pro._paypal", side_effect=paypal_pro.PayPalProviderError("private detail")):
            response = self.client.post("/api/paypal/order", json={})

        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.get_json()["error"], "Could not reach PayPal. Please try again.")

    def test_paypal_auth_error_is_not_reported_as_a_customer_payment_failure(self):
        with patch("paypal_pro._paypal", return_value=PayPalResponse(401, {})):
            response = self.client.post("/api/paypal/capture", json={"orderID": "ORDER123"})

        self.assertEqual(response.status_code, 502)

    def test_invalid_verify_body_returns_client_error(self):
        response = self.client.post("/api/verify", json=[])

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "Invalid or expired code")


if __name__ == "__main__":
    unittest.main()
