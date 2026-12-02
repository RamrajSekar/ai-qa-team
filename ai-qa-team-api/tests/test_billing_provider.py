"""Provider contracts and signed-envelope rejection; no provider/network calls."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with patch.dict(os.environ, {"MONGO_URI": "mongodb://127.0.0.1:27129", "MONGO_DB": "billing_unit_fixture",
    "REDIS_HOST": "127.0.0.1", "REDIS_PORT": "6399", "REDIS_USERNAME": "", "REDIS_PASSWORD": "",
    "JWT_SECRET_KEY": "synthetic-unit-only", "SESSION_SECRET_KEY": "synthetic-unit-only"}):
    from app.config import settings, BillingSettings
    from app.services.billing.stripe_provider import StripeProvider, API_VERSION, hosted_url, plain
    from app.services.ai.managed_spend import qualified_model
    from app.services.ai.ai_usage_policy import AIUsageError
from fastapi import HTTPException
import stripe


class BillingProviderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.config = BillingSettings(mode="test", stripe_webhook_secret="whsec_synthetic", app_origin="https://example.com",
            stripe_portal_configuration="bpc_fixture")
        self.config_patch = patch.object(settings, "billing", self.config); self.config_patch.start()
        self.addCleanup(self.config_patch.stop)

    def signed(self, event, timestamp=None):
        body = json.dumps(event).encode(); now = timestamp if timestamp is not None else int(time.time())
        digest = hmac.new(b"whsec_synthetic", str(now).encode() + b"." + body, hashlib.sha256).hexdigest()
        return body, f"t={now},v1={digest}"

    async def test_customer_refunds_project_amount_and_status_in_test_mode(self):
        refund = {"id": "re_fixture", "charge": "ch_fixture", "customer": "cus_fixture", "currency": "usd",
            "amount": 9830, "created": 1796148485, "status": "succeeded", "reason": "requested_by_customer"}
        charge = {"id": "ch_fixture", "customer": "cus_fixture", "livemode": False, "refunds": {"data": [
            {**refund, "amount": 500, "status": "pending", "created": refund["created"] + 1}, refund]}}
        list_charges = AsyncMock(return_value={"data": [charge]})
        provider = StripeProvider(client=SimpleNamespace(v1=SimpleNamespace(charges=SimpleNamespace(list_async=list_charges))))
        self.assertEqual(await provider.recent_refunds("cus_fixture", livemode=False), [
            {"amount_cents": 500, "status": "pending", "created_at": 1796148486},
            {"amount_cents": 9830, "status": "succeeded", "created_at": 1796148485}])
        list_charges.assert_awaited_once_with({"customer": "cus_fixture", "limit": 20, "expand": ["data.refunds"]})
        for key, invalid in (("livemode", True), ("customer", "cus_other")):
            with self.subTest(key=key):
                list_charges.return_value = {"data": [{**charge, key: invalid}]}
                with self.assertRaisesRegex(HTTPException, "Refund history could not be verified"):
                    await provider.recent_refunds("cus_fixture", livemode=False)
        list_charges.return_value = {"data": [{**charge, "refunds": {"data": [{**refund, "charge": "ch_other"}]}}]}
        with self.assertRaisesRegex(HTTPException, "Refund history could not be verified"):
            await provider.recent_refunds("cus_fixture", livemode=False)

    async def test_refunds_route_uses_account_admin_and_matching_billing_mode(self):
        from fastapi import Response
        from app.routes import billing_routes

        billing = {"provider": "stripe", "livemode": False, "customer_id": "cus_fixture"}
        account = {"billing": billing}
        provider = SimpleNamespace(recent_refunds=AsyncMock(return_value=[]))
        response = Response()
        with patch.object(billing_routes, "scoped", new_callable=AsyncMock, return_value=account) as scoped, \
                patch.object(billing_routes.billing_providers, "resolve", return_value=provider):
            self.assertEqual(await billing_routes.refunds(response, "owner"), {"test_mode": True, "refunds": []})
            scoped.assert_awaited_once_with("owner", admin=True)
            provider.recent_refunds.assert_awaited_once_with("cus_fixture", livemode=False)
            provider.recent_refunds.reset_mock()
            billing["livemode"] = True
            self.assertEqual(await billing_routes.refunds(response, "owner"), {"test_mode": True, "refunds": []})
            provider.recent_refunds.assert_not_awaited()
        self.assertEqual(response.headers["Cache-Control"], "private, no-store")

    def test_signature_mode_version_tenant_and_staleness(self):
        provider = StripeProvider()
        event = {"id": "evt_fixture", "type": "invoice.paid", "api_version": API_VERSION, "livemode": False,
            "data": {"object": {"id": "in_fixture"}}}
        self.assertEqual(provider.verify_event(*self.signed(event))["id"], "evt_fixture")
        for changed in ({**event, "livemode": True}, {**event, "api_version": "old"}, {**event, "account": "acct_other"}):
            with self.assertRaises(HTTPException): provider.verify_event(*self.signed(changed))
        with self.assertRaises(HTTPException): provider.verify_event(*self.signed(event, int(time.time()) - 600))
        payload, signature = self.signed(event)
        with self.assertRaises(HTTPException): provider.verify_event(payload + b" ", signature)

    def test_sdk17_plain_objects_and_hosted_url_restrictions(self):
        obj = stripe.StripeObject.construct_from({"id": "in_fixture", "lines": {"data": [{"id": "il_fixture"}]}}, None)
        self.assertEqual(plain(obj)["lines"]["data"][0]["id"], "il_fixture")
        for url in ("http://checkout.stripe.com/a", "https://checkout.stripe.com.evil.test/a", "https://a@checkout.stripe.com/a", "https://checkout.stripe.com:8443/a"):
            with self.assertRaises(HTTPException): hosted_url(url, "checkout.stripe.com")

    def test_spend_rejects_invalid_output_bounds(self):
        for value in (0, -1, True, "100", None):
            with self.assertRaises(AIUsageError): qualified_model("gpt-4o-mini", value)

    async def test_checkout_uses_saved_identity_server_price_and_no_payment_method_list(self):
        create = AsyncMock(return_value={"id": "cs_fixture", "livemode": False, "url": "https://checkout.stripe.com/c/pay/fixture"})
        provider = StripeProvider(client=SimpleNamespace(v1=SimpleNamespace(checkout=SimpleNamespace(sessions=SimpleNamespace(create_async=create)))))
        operation = {"_id": "saved", "price_id": "price_saved", "integration_identifier": "ai-qa-team-abcdefgh", "expires_at": 1900000000}
        await provider.checkout(operation, "cus_fixture"); await provider.checkout(operation, "cus_fixture")
        self.assertEqual(create.call_args_list[0], create.call_args_list[1])
        params = create.call_args.args[0]
        self.assertEqual(params["line_items"], [{"price": "price_saved", "quantity": 1}])
        self.assertNotIn("payment_method_types", params)
        self.assertEqual(create.call_args.kwargs["options"]["idempotency_key"], "checkout:saved")

    async def test_portal_requires_period_end_cancellation_and_disabled_plan_changes(self):
        retrieve = AsyncMock(return_value={"active": True, "features": {"subscription_update": {"enabled": False},
            "subscription_cancel": {"enabled": True, "mode": "at_period_end"}}})
        create = AsyncMock(return_value=SimpleNamespace(url="https://billing.stripe.com/p/session/fixture"))
        provider = StripeProvider(client=SimpleNamespace(v1=SimpleNamespace(billing_portal=SimpleNamespace(
            configurations=SimpleNamespace(retrieve_async=retrieve), sessions=SimpleNamespace(create_async=create)))))
        self.assertTrue((await provider.portal("cus_fixture")).startswith("https://billing.stripe.com/"))
        self.assertEqual(create.call_args.args[0]["return_url"], "https://example.com/settings/account/billing")
        retrieve.return_value["features"]["subscription_cancel"]["enabled"] = False
        with self.assertRaises(HTTPException): await provider.portal("cus_fixture")
        self.assertEqual(create.await_count, 1)

    async def test_cancel_portal_opens_stripe_confirmation_for_the_linked_subscription(self):
        retrieve = AsyncMock(return_value={"active": True, "features": {"subscription_update": {"enabled": False},
            "subscription_cancel": {"enabled": True, "mode": "at_period_end"}}})
        create = AsyncMock(return_value=SimpleNamespace(url="https://billing.stripe.com/p/session/fixture"))
        provider = StripeProvider(client=SimpleNamespace(v1=SimpleNamespace(billing_portal=SimpleNamespace(
            configurations=SimpleNamespace(retrieve_async=retrieve), sessions=SimpleNamespace(create_async=create)))))
        await provider.portal("cus_fixture", cancel_subscription="sub_fixture")
        params = create.call_args.args[0]
        self.assertEqual(params["customer"], "cus_fixture")
        self.assertEqual(params["return_url"], "https://example.com/settings/account/plans")
        self.assertEqual(params["flow_data"], {"type": "subscription_cancel",
            "subscription_cancel": {"subscription": "sub_fixture"},
            "after_completion": {"type": "redirect", "redirect": {"return_url": params["return_url"]}}})

    async def test_paid_invoice_handles_current_api_and_rejects_proration(self):
        invoice = {"status": "paid", "customer": "cus_fixture", "parent": {"subscription_details": {"subscription": "sub_fixture"}},
            "lines": {"data": [{"quantity": 1, "pricing": {"price_details": {"price": "price_fixture"}},
                "parent": {"subscription_item_details": {"proration": False}}, "period": {"end": 1900000000}}]},
            "amount_paid": 4900, "subtotal": 4900, "currency": "usd", "livemode": False, "billing_reason": "subscription_create"}
        retrieve = AsyncMock(return_value=invoice)
        provider = StripeProvider(client=SimpleNamespace(v1=SimpleNamespace(invoices=SimpleNamespace(retrieve_async=retrieve))))
        linked_subscription = {"id": "sub_fixture", "customer": "cus_fixture", "livemode": False,
                               "latest_invoice": "in_fixture", "status": "active", "start_date": 1897408000}
        provider.subscription = AsyncMock(return_value=linked_subscription)
        result = await provider.paid_invoice("in_fixture")
        self.assertTrue(result.current); self.assertEqual(result.price_id, "price_fixture")
        self.assertEqual(result.subscription_started_at, 1897408000)
        linked_subscription["customer"] = "cus_other"
        self.assertIsNone((await provider.paid_invoice("in_fixture")).subscription_started_at)
        invoice["lines"]["data"][0]["parent"]["subscription_item_details"]["proration"] = True
        with self.assertRaises(HTTPException): await provider.paid_invoice("in_fixture")
        invoice["parent"] = None
        with self.assertRaises(HTTPException): await provider.paid_invoice("in_fixture")

    async def test_raw_webhook_route_rejects_tampering_before_dispatch(self):
        from fastapi import FastAPI
        from httpx import AsyncClient, ASGITransport
        from app.routes import billing_routes
        provider = StripeProvider()
        provider.normalize_event = AsyncMock(return_value=[])
        app = FastAPI(); app.include_router(billing_routes.router)
        body, signature = self.signed({"id": "evt_fixture", "type": "synthetic.unhandled", "api_version": API_VERSION,
            "livemode": False, "data": {"object": {"id": "obj_fixture"}}})
        with patch.object(billing_routes.billing_providers, "resolve", return_value=provider):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://fixture") as client:
                response = await client.post("/billing/webhooks/stripe", content=body + b" ", headers={"stripe-signature": signature})
                self.assertEqual(response.status_code, 400); provider.normalize_event.assert_not_awaited()
                response = await client.post("/billing/webhooks/stripe", content=body, headers={"stripe-signature": signature})
                self.assertEqual(response.status_code, 200); self.assertEqual(response.json(), {"received": True})
                response = await client.post("/billing/webhooks/unknown", content=body)
                self.assertEqual(response.status_code, 404)


if __name__ == "__main__": unittest.main()
