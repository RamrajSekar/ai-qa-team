"""Exercise the quote, pending payment and signed-event application boundaries."""
from collections import defaultdict
from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from test_billing_provider import settings
from fastapi import HTTPException
from stripe._util import convert_to_stripe_object

from app.config import FeatureFlags
from app.services.account_usage_experience import AccountUsageExperience
from app.services.billing.contracts import PaidInvoice
from app.services.billing.service import timestamp
from app.services.billing.stripe_provider import StripeProvider, plain
from app.services.billing.upgrades import PlanUpgrades, proration
from app.services.resource_quota import fingerprint


class PlanUpgradeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        config = SimpleNamespace(stripe_price_ids={"team": "price_team", "business": "price_business"})
        for mock in (patch.object(settings, "features", FeatureFlags(billing_plan_upgrades=True)),
                patch("app.services.billing.upgrades.require_configuration", return_value=config)):
            mock.start()
            self.addCleanup(mock.stop)
        self.provider = StripeProvider()
        self.renews = timestamp() + 14 * 86400
        self.binding_id = fingerprint(["stripe", False, "sub_fixture"])
        self.account = {"_id": "account", "subscription": {"plan": "team", "status": "active",
            "entitlement_version": 2, "ai_allowance_version": 1, "usage": {"projects_used": 2}},
            "billing": {"subscription_id": self.binding_id, "provider": "stripe", "status": "active",
                "customer_id": "cus_fixture", "livemode": False, "paid_until": self.renews,
                "latest_paid_invoice": "in_team"}}
        self.binding = {"_id": self.binding_id, "account_id": self.account["_id"], "provider_subscription_id": "sub_fixture",
            "customer_id": "cus_fixture", "plan": "team", "price_id": "price_team", "monthly_cents": 4900}
        self.current = {"id": "sub_fixture", "customer": "cus_fixture", "status": "active", "livemode": False,
            "latest_invoice": "in_team", "collection_method": "charge_automatically",
            "items": {"data": [{"id": "si_fixture", "price": {"id": "price_team"}, "quantity": 1,
                "current_period_end": self.renews}]}}
        self.provider.subscription = AsyncMock(side_effect=lambda _: deepcopy(self.current))
        self.provider.price = AsyncMock(return_value={"active": True, "livemode": False, "currency": "usd",
            "type": "recurring", "unit_amount": 14900, "recurring": {"interval": "month", "interval_count": 1}})
        self.provider.preview_upgrade = AsyncMock(side_effect=lambda _sub, _item, _price, at: self.invoice(at))
        self.provider.submit_upgrade = AsyncMock(return_value={**self.current, "latest_invoice": "in_upgrade"})
        result = SimpleNamespace(modified_count=1)
        self.db = defaultdict(lambda: SimpleNamespace(find_one=AsyncMock(return_value=None),
            update_one=AsyncMock(return_value=result), insert_one=AsyncMock()))
        self.db["billing_subscriptions"].find_one.return_value = self.binding
        self.db["customer_accounts"].find_one.return_value = self.account
        self.db["ai_spend_control"].find_one.return_value = {"initialized": True}
        self.operation = None
        self.ops = self.db["billing_plan_upgrades"]

        async def replace(_filter, operation, **_options):
            self.operation = deepcopy(operation)

        async def update(_filter, update, **_options):
            self.operation.update(update["$set"])
            return result

        async def lookup(query, **_options):
            if not self.operation:
                return None
            for k, v in query.items():
                actual = self.operation.get(k)
                if isinstance(v, dict) and "$in" in v:
                    if actual not in v["$in"]:
                        return None
                elif actual != v:
                    return None
            return deepcopy(self.operation)

        self.ops.replace_one = AsyncMock(side_effect=replace)
        self.ops.update_one.side_effect = update
        self.ops.find_one.side_effect = lookup
        self.service = PlanUpgrades(self.db, self.provider)

        async def transaction(work):
            return await work(object())

        self.service.quota.transaction = transaction
        self.user = {"_id": "owner"}

    def invoice(self, at, status="open"):
        def line(price, amount):
            return {"amount": amount, "quantity": 1, "period": {"start": at, "end": self.renews},
                "pricing": {"price_details": {"price": price}},
                "parent": {"subscription_item_details": {"proration": True}}}
        return {"id": "in_upgrade", "status": status, "livemode": False, "currency": "usd",
            "customer": "cus_fixture", "parent": {"subscription_details": {"subscription": "sub_fixture"}},
            "billing_reason": "subscription_update", "amount_due": 5000, "total": 5000, "subtotal": 5000,
            "amount_paid": 5000 if status == "paid" else 0, "amount_remaining": 0 if status == "paid" else 5000,
            "hosted_invoice_url": "https://invoice.stripe.com/i/fixture",
            "lines": {"data": [line("price_team", -2450), line("price_business", 7450)]}}

    async def test_quote_and_decline_keep_team_until_invoice_and_subscription_confirm(self):
        quote = await self.service.quote(self.account, self.user)
        self.assertEqual(quote["amount_due"], 5000)
        self.provider.submit_upgrade.assert_not_awaited()
        at = self.operation["proration_date"]
        self.provider.invoice = AsyncMock(return_value=self.invoice(at))
        response = await self.service.confirm(self.account, self.user, quote["quote_id"])
        self.assertEqual(response, {"payment_url": "https://invoice.stripe.com/i/fixture"})
        self.assertEqual(self.operation["state"], "AWAITING_PAYMENT")
        with self.assertRaises(HTTPException):
            await self.service.confirm(self.account, self.user, quote["quote_id"])
        self.provider.submit_upgrade.assert_awaited_once()
        self.db["customer_accounts"].update_one.assert_not_awaited()
        self.provider.invoice.return_value = self.invoice(at, "paid")
        with self.assertRaises(HTTPException) as pending:
            await self.service.paid("evt_fixture", "in_upgrade")
        self.assertEqual(pending.exception.status_code, 503)
        self.current["items"]["data"][0]["price"] = {"id": "price_business"}
        await self.service.paid("evt_fixture", "in_upgrade")
        await self.service.paid("evt_duplicate", "in_upgrade")
        self.assertEqual(self.operation["state"], "APPLIED")
        change = self.db["customer_accounts"].update_one.call_args.args[1]["$set"]
        self.assertEqual(change["subscription.plan"], "business")
        self.assertNotIn("subscription.usage", change)
        self.assertNotIn("billing.paid_until", change)
        self.db["billing_payment_receipts"].insert_one.assert_awaited_once()

    async def test_wrong_actor_changed_amount_and_scheduled_cancel_are_rejected(self):
        quote = await self.service.quote(self.account, self.user)
        with self.assertRaises(HTTPException):
            await self.service.confirm(self.account, {"_id": "other"}, quote["quote_id"])
        changed = self.invoice(self.operation["proration_date"])
        changed["amount_due"] = 7500
        with self.assertRaises(HTTPException):
            proration(changed, self.operation)
        self.provider.preview_upgrade.return_value = changed
        self.provider.preview_upgrade.side_effect = None
        with self.assertRaises(HTTPException):
            await self.service.confirm(self.account, self.user, quote["quote_id"])
        self.account["billing"]["cancel_at_period_end"] = True
        self.assertFalse((await self.service.status(self.account))["upgrade_available"])
        self.provider.submit_upgrade.assert_not_awaited()

    async def test_preview_separates_future_renewal_from_immediate_charge(self):
        await self.service.quote(self.account, self.user)
        invoice = self.invoice(self.operation["proration_date"])
        invoice["lines"]["data"].append({"amount": 14900, "quantity": 1,
            "period": {"start": self.renews, "end": self.renews + 30 * 86400},
            "pricing": {"price_details": {"price": "price_business"}},
            "parent": {"subscription_item_details": {"proration": False}}})
        invoice.update(subtotal=19900, total=19900, amount_due=19900)
        self.assertEqual(proration(invoice, self.operation, preview=True), 5000)
        with self.assertRaises(HTTPException):
            proration(invoice, self.operation)

    async def test_stripe_invoice_item_prorations_are_bound_to_the_subscription(self):
        await self.service.quote(self.account, self.user)
        invoice = self.invoice(self.operation["proration_date"])
        line = invoice["lines"]["data"][0]
        line.update(quantity=None, quantity_decimal="1.000", parent={
            "type": "invoice_item_details", "invoice_item_details": {
                "proration": True, "subscription": self.operation["subscription_id"]}})
        self.assertEqual(proration(invoice, self.operation, preview=True), 5000)
        line["parent"]["invoice_item_details"]["subscription"] = "sub_other"
        with self.assertRaisesRegex(HTTPException, "subscription line ownership"):
            proration(invoice, self.operation, preview=True)

    async def test_stripe_sdk_decodes_precise_quantities_before_validation(self):
        await self.service.quote(self.account, self.user)
        invoice = self.invoice(self.operation["proration_date"], "paid")
        invoice["object"] = "invoice"
        invoice["lines"]["object"] = "list"
        for line in invoice["lines"]["data"]:
            line.update(object="line_item", quantity_decimal="1.000")
        decoded = plain(convert_to_stripe_object(invoice))
        self.assertIsInstance(decoded["lines"]["data"][0]["quantity_decimal"], Decimal)
        self.assertEqual(proration(decoded, self.operation, preview=True), 5000)
        self.assertEqual(self.service.invoice_matches(decoded, self.operation), 5000)
        decoded["lines"]["data"][0]["quantity_decimal"] = Decimal("1.1")
        with self.assertRaisesRegex(HTTPException, "line quantity or amount"):
            proration(decoded, self.operation, preview=True)

    async def test_stripe_tax_adjusts_the_quote_and_paid_invoice_by_the_same_amount(self):
        await self.service.quote(self.account, self.user)
        invoice = self.invoice(self.operation["proration_date"], "paid")
        invoice.update(object="invoice", subtotal=9907, total_excluding_tax=9907, total=9747, amount_due=9747,
            amount_paid=9747, automatic_tax={"enabled": True, "status": "complete"})
        invoice["lines"]["object"] = "list"
        invoice["total_taxes"] = []
        for line, (amount, tax_amount) in zip(invoice["lines"]["data"], [(-4854, -308), (14761, 148)]):
            tax = {"amount": tax_amount, "tax_behavior": "exclusive"}
            line.update(object="line_item", amount=amount, quantity_decimal="1", taxes=[tax])
            invoice["total_taxes"].append(tax.copy())
        decoded = plain(convert_to_stripe_object(invoice))
        self.assertEqual(proration(decoded, self.operation, preview=True), 9747)
        self.assertEqual(self.service.invoice_matches(decoded, self.operation), 9747)
        decoded["total_taxes"][0]["amount"] = -307
        with self.assertRaisesRegex(HTTPException, "Stripe tax totals"):
            proration(decoded, self.operation, preview=True)

    async def test_cancellation_preserves_access_until_stripe_ends_the_subscription(self):
        self.account["subscription"]["plan"] = "business"
        self.service.billing.quota.transaction = self.service.quota.transaction
        self.current["cancel_at_period_end"] = False
        self.current["cancel_at"] = self.renews
        await self.service.billing.subscription_changed("evt_scheduled", "sub_fixture")
        scheduled = self.db["customer_accounts"].update_one.call_args.args[1]["$set"]
        self.assertEqual(scheduled, {"billing.cancel_at_period_end": False, "billing.cancel_at": self.renews})
        self.current["status"] = "canceled"
        await self.service.billing.subscription_changed("evt_ended", "sub_fixture")
        ended = self.db["customer_accounts"].update_one.call_args.args[1]["$set"]
        self.assertEqual(ended["subscription.plan"], "free")
        self.assertIsNone(ended["billing.cancel_at"])
        self.assertNotIn("subscription.usage", ended)

    async def test_cancellation_and_refund_leave_the_account_ended_in_either_order(self):
        billing = self.service.billing
        billing.quota.transaction = self.service.quota.transaction
        self.db["billing_payment_receipts"].find_one.return_value = {
            "account_id": self.account["_id"], "binding_id": self.binding_id,
        }
        self.current["status"] = "canceled"

        async def update(query, updates, **_options):
            for key, expected in query.items():
                parent, _, field = key.partition(".")
                actual = self.account.get(parent, {}).get(field) if field else self.account.get(parent)
                if (isinstance(expected, dict) and actual == expected["$ne"]) or (
                        not isinstance(expected, dict) and actual != expected):
                    return SimpleNamespace(matched_count=0)
            for operator, fields in updates.items():
                for key, value in fields.items():
                    parent, field = key.split(".")
                    if operator == "$set":
                        self.account[parent][field] = value
                    else:
                        self.account[parent].pop(field, None)
            return SimpleNamespace(matched_count=1)

        self.db["customer_accounts"].update_one.side_effect = update
        for refund_first in (True, False):
            with self.subTest(refund_first=refund_first):
                self.account["subscription"]["plan"] = "business"
                self.account["billing"]["status"] = "active"
                if refund_first:
                    self.assertEqual(await billing.payment_review("evt_refund", "in_team", "refund"), {"review_required": True})
                    self.assertEqual(self.account["billing"]["status"], "review_required")
                await billing.subscription_changed("evt_ended", "sub_fixture")
                if not refund_first:
                    self.assertEqual(await billing.payment_review("evt_refund", "in_team", "refund"), {"review_required": False})
                self.assertEqual(self.account["subscription"]["plan"], "free")
                self.assertEqual(self.account["billing"]["status"], "ended")
                self.assertNotIn("review_reason", self.account["billing"])
        self.assertEqual(self.db["billing_invoice_reviews"].update_one.await_count, 2)
        self.assertEqual(self.db["billing_state_receipts"].insert_one.await_count, 4)

    async def test_new_paid_checkout_can_replace_only_a_confirmed_ended_subscription(self):
        billing = self.service.billing
        billing.quota.transaction = self.service.quota.transaction
        self.account["subscription"]["plan"] = "free"
        self.account["billing"].update(status="ended", checkout_operation="checkout_new", paid_until=self.renews + 100)
        self.db["billing_customer_owners"].find_one.return_value = {"account_id": self.account["_id"]}
        self.db["billing_subscriptions"].find_one.return_value = None
        self.db["billing_checkout_operations"].find_one.return_value = {
            "_id": "checkout_new", "price_id": "price_team", "plan": "team", "limits": {}, "monthly_cents": 4900,
        }
        self.provider.paid_invoice = AsyncMock(return_value=PaidInvoice("stripe", "in_new", "cus_fixture",
            "sub_new", "price_team", 4900, 4900, "usd", self.renews, False, True, "subscription_create"))

        with self.assertRaisesRegex(HTTPException, "This payment requires billing review"):
            await billing.paid("evt_new", "in_new")
        self.db["customer_accounts"].update_one.assert_not_awaited()
        self.db["billing_subscriptions"].insert_one.assert_not_awaited()

        async def stop(query, **_options):
            if query["_id"] == self.binding_id:
                return {"state": "canceled"}

        self.db["billing_subscription_stops"].find_one.side_effect = stop
        self.assertEqual(await billing.paid("evt_new", "in_new"), {"applied": True})
        update = self.db["customer_accounts"].update_one.call_args.args[1]["$set"]
        self.assertEqual(update["subscription.plan"], "team")
        self.assertEqual(update["billing"]["provider_subscription_id"], "sub_new")
        self.assertEqual(update["billing"]["paid_until"], self.renews)

    async def test_sandbox_status_recovers_an_existing_schedule_without_another_webhook(self):
        self.account["billing"]["provider_subscription_id"] = "sub_fixture"
        self.current.update(cancel_at=self.renews, cancel_at_period_end=False)
        with patch.object(settings.billing, "stripe_portal_configuration", "bpc_fixture"):
            status = await self.service.billing.status(self.account)
            self.assertEqual(status["cancel_at"], self.renews)
            self.assertIsNone((await self.service.billing.subscription_timing(self.account))["renews_at"])
            self.assertFalse(status["cancel_available"])
            self.assertTrue(status["portal_available"])
            self.current["customer"] = "cus_unrelated"
            status = await self.service.billing.status(self.account)
        self.assertIsNone(status["cancel_at"])
        self.assertEqual((await self.service.billing.subscription_timing(self.account))["renews_at"], self.renews)
        self.db["customer_accounts"].update_one.assert_not_awaited()

    async def test_account_usage_exposes_subscription_timing_without_provider_identifiers(self):
        self.account["billing"]["provider_subscription_id"] = "sub_fixture"
        self.current.update(cancel_at=self.renews, cancel_at_period_end=False)
        with patch("app.services.billing.registry.billing_providers.resolve", return_value=self.provider):
            subscription, experience = await AccountUsageExperience(self.db).view(
                self.account, self.user, self.account["subscription"])
        self.assertEqual(subscription["plan"], "team")
        self.assertEqual(experience["subscription_timing"], {"cancel_at": self.renews, "renews_at": None, "ended": False})

    async def test_cancellation_link_rechecks_the_subscription_customer(self):
        self.account["billing"]["provider_subscription_id"] = "sub_fixture"
        self.provider.portal = AsyncMock(return_value="https://billing.stripe.com/p/session/fixture")
        with patch.object(settings.billing, "stripe_portal_configuration", "bpc_fixture"):
            self.current["customer"] = "cus_other"
            with self.assertRaises(HTTPException):
                await self.service.billing.cancellation_portal(self.account)
            self.provider.portal.assert_not_awaited()
            self.current["customer"] = "cus_fixture"
            self.assertTrue(self.service.billing.can_cancel(self.account))
            await self.service.billing.cancellation_portal(self.account)
        self.provider.portal.assert_awaited_once_with("cus_fixture", cancel_subscription="sub_fixture")
