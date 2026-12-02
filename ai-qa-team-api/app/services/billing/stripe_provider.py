"""All Stripe objects/API calls stay inside this adapter. No raw provider errors escape."""
from urllib.parse import urlsplit

from fastapi import HTTPException
import stripe

from app.config import settings
from app.services.billing.contracts import PaidInvoice, BillingEvent

API_VERSION = "2026-11-18.endive"


def plain(value):
    return value.to_dict() if hasattr(value, "to_dict") else dict(value)


def object_id(value):
    return value.get("id") if isinstance(value, dict) else value


def hosted_url(value, host):
    url = urlsplit(value or "")
    if url.scheme != "https" or url.hostname != host or url.username or url.password or url.port not in (None, 443):
        raise HTTPException(502, "The billing provider returned an invalid hosted page.")
    return value


class StripeProvider:
    name = "stripe"
    hosted_domains = {"checkout": "checkout.stripe.com", "portal": "billing.stripe.com", "invoice": "invoice.stripe.com"}

    def __init__(self, *, client=None):
        self._client = client
        self._http = None

    async def aclose(self):
        if self._http is not None:
            await self._http.close_async()

    @property
    def client(self):
        if self._client is not None:
            return self._client
        config = settings.billing
        if not config.stripe_key:
            raise HTTPException(503, "Billing provider is not configured.")
        self._http = stripe.HTTPXClient(timeout=20)
        self._client = stripe.StripeClient(config.stripe_key.get_secret_value(), stripe_version=API_VERSION,
            http_client=self._http, max_network_retries=0)
        return self._client

    async def create_customer(self, account_id, operation_id):
        customer = await self.client.v1.customers.create_async({"metadata": {"application": "ai-qa-team", "account_id": account_id}},
            options={"idempotency_key": "customer:" + operation_id})
        return customer.id

    async def price(self, price_id):
        return plain(await self.client.v1.prices.retrieve_async(price_id))

    async def recent_refunds(self, customer_id, *, livemode):
        charges = await self.client.v1.charges.list_async({
            "customer": customer_id, "limit": 20, "expand": ["data.refunds"],
        })
        refunds = []
        for charge in plain(charges)["data"]:
            if object_id(charge.get("customer")) != customer_id or charge.get("livemode") is not livemode:
                raise HTTPException(502, "Refund history could not be verified.")
            expanded = charge.get("refunds")
            if not isinstance(expanded, dict) or not isinstance(expanded.get("data"), list):
                raise HTTPException(502, "Refund history could not be verified.")
            for refund in expanded["data"]:
                if (object_id(refund.get("charge")) != charge["id"]
                        or refund.get("currency") != "usd" or type(refund.get("amount")) is not int
                        or refund["amount"] <= 0 or type(refund.get("created")) is not int
                        or refund.get("status") not in ("pending", "requires_action", "succeeded", "failed", "canceled")):
                    raise HTTPException(502, "Refund history could not be verified.")
                refunds.append({"amount_cents": refund["amount"], "status": refund["status"], "created_at": refund["created"]})
        return sorted(refunds, key=lambda refund: refund["created_at"], reverse=True)[:10]

    async def checkout(self, operation, customer_id):
        if settings.billing.mode == "live":
            await self.portal_policy()
        origin = str(settings.billing.app_origin).rstrip("/")
        params = {"mode": "subscription", "customer": customer_id,
            "line_items": [{"price": operation["price_id"], "quantity": 1}],
            "success_url": origin + "/settings/account/plans?checkout=returned",
            "cancel_url": origin + "/settings/account/plans?checkout=cancelled",
            "client_reference_id": operation["_id"], "integration_identifier": operation["integration_identifier"],
            "subscription_data": {"metadata": {"operation_id": operation["_id"]}},
            "expires_at": operation["expires_at"]}
        if settings.billing.mode == "live":
            params.update(automatic_tax={"enabled": True}, billing_address_collection="required",
                consent_collection={"terms_of_service": "required"})
        session = plain(await self.client.v1.checkout.sessions.create_async(params,
            options={"idempotency_key": "checkout:" + operation["_id"]}))
        if session.get("livemode") != (settings.billing.mode == "live"):
            raise HTTPException(502, "Billing environment mismatch.")
        return {"id": session["id"], "url": hosted_url(session["url"], "checkout.stripe.com")}

    async def portal_policy(self):
        if not settings.billing.stripe_portal_configuration:
            raise HTTPException(503, "Billing management is not configured.")
        configuration = plain(await self.client.v1.billing_portal.configurations.retrieve_async(settings.billing.stripe_portal_configuration))
        features = configuration.get("features", {})
        if (not configuration.get("active") or features.get("subscription_update", {}).get("enabled")
                or features.get("subscription_cancel", {}).get("enabled") is not True
                or features.get("subscription_cancel", {}).get("mode") != "at_period_end"):
            raise HTTPException(503, "Billing portal policy requires review.")

    async def portal(self, customer_id, *, cancel_subscription=None):
        await self.portal_policy()
        return_path = "/settings/account/plans" if cancel_subscription else "/settings/account/billing"
        return_url = str(settings.billing.app_origin).rstrip("/") + return_path
        params = {"customer": customer_id, "configuration": settings.billing.stripe_portal_configuration, "return_url": return_url}
        if cancel_subscription:
            params["flow_data"] = {"type": "subscription_cancel", "subscription_cancel": {"subscription": cancel_subscription},
                "after_completion": {"type": "redirect", "redirect": {"return_url": return_url}}}
        session = await self.client.v1.billing_portal.sessions.create_async(params)
        return hosted_url(session.url, "billing.stripe.com")

    def verify_event(self, payload, signature):
        if not settings.billing.stripe_webhook_secret:
            raise HTTPException(503, "Billing webhook is not configured.")
        try:
            event = stripe.Webhook.construct_event(payload, signature,
                settings.billing.stripe_webhook_secret.get_secret_value(), tolerance=300)
            result = plain(event)
            if result.get("account") or result.get("api_version") != API_VERSION:
                raise ValueError("Unsupported event context")
            if result.get("livemode") != (settings.billing.mode == "live"):
                raise ValueError("Environment mismatch")
            return result
        except (ValueError, stripe.SignatureVerificationError):
            raise HTTPException(400, "Invalid billing webhook.") from None

    async def subscription(self, subscription_id):
        return plain(await self.client.v1.subscriptions.retrieve_async(subscription_id))

    async def invoice(self, invoice_id):
        return plain(await self.client.v1.invoices.retrieve_async(invoice_id))

    async def preview_upgrade(self, subscription_id, item_id, price_id, proration_date):
        return plain(await self.client.v1.invoices.create_preview_async({
            "subscription": subscription_id,
            "subscription_details": {"items": [{"id": item_id, "price": price_id, "quantity": 1}],
                "proration_date": proration_date, "proration_behavior": "always_invoice"},
        }))

    async def submit_upgrade(self, upgrade):
        return plain(await self.client.v1.subscriptions.update_async(upgrade["subscription_id"], {
            "items": [{"id": upgrade["item_id"], "price": upgrade["price_id"], "quantity": 1}],
            "proration_date": upgrade["proration_date"], "proration_behavior": "always_invoice",
            "payment_behavior": "pending_if_incomplete",
        }, options={"idempotency_key": "account-upgrade:" + upgrade["quote_id"]}))

    def upgrade_payment_url(self, invoice):
        if invoice.get("status") == "open" and invoice.get("hosted_invoice_url"):
            return hosted_url(invoice["hosted_invoice_url"], self.hosted_domains["invoice"])
        return None

    async def paid_invoice(self, invoice_id):
        invoice = plain(await self.client.v1.invoices.retrieve_async(invoice_id))
        subscription_id = object_id(((invoice.get("parent") or {}).get("subscription_details") or {}).get("subscription"))
        if not subscription_id or invoice.get("status") != "paid":
            raise HTTPException(409, "A paid subscription invoice is required.")
        subscription = await self.subscription(subscription_id)
        lines = invoice.get("lines", {})
        if lines.get("has_more") or len(lines.get("data", [])) != 1:
            raise HTTPException(409, "This invoice requires billing review.")
        line = lines["data"][0]
        price_id = object_id(((line.get("pricing") or {}).get("price_details") or {}).get("price"))
        if line.get("quantity") != 1 or not price_id or ((line.get("parent") or {}).get("subscription_item_details") or {}).get("proration"):
            raise HTTPException(409, "This invoice requires billing review.")
        start = subscription.get("start_date")
        customer_id = object_id(invoice.get("customer"))
        verified_start = (start if type(start) is int and start > 0
                          and subscription.get("id") == subscription_id
                          and customer_id and object_id(subscription.get("customer")) == customer_id
                          and type(invoice.get("livemode")) is bool
                          and subscription.get("livemode") is invoice.get("livemode") else None)
        return PaidInvoice(self.name, invoice_id, customer_id, subscription_id,
            price_id, invoice.get("amount_paid", 0), invoice.get("subtotal", 0), invoice.get("currency", ""),
            line.get("period", {}).get("end", 0), bool(invoice.get("livemode")),
            object_id(subscription.get("latest_invoice")) == invoice_id and subscription.get("status") == "active",
            invoice.get("billing_reason", ""), subscription_started_at=verified_start)

    async def invoice_for_payment(self, payment_intent_id):
        payments = plain(await self.client.v1.invoice_payments.list_async({"payment": {"type": "payment_intent", "payment_intent": payment_intent_id}, "limit": 2}))
        rows = payments.get("data", [])
        if payments.get("has_more") or len(rows) != 1:
            raise HTTPException(409, "The payment requires billing review.")
        return object_id(rows[0].get("invoice"))

    async def normalize_event(self, event):
        kind, identity = event.get("type"), event["id"]
        reference = event.get("data", {}).get("object", {}).get("id")
        if not reference:
            raise HTTPException(400, "Invalid billing event.")
        if kind == "invoice.paid":
            upgrade = event.get("livemode") is False and event["data"]["object"].get("billing_reason") == "subscription_update"
            action = "upgrade_paid" if upgrade else "paid"
            return [BillingEvent(identity, action, reference)]
        if kind in ("customer.subscription.updated", "customer.subscription.deleted", "customer.subscription.paused", "customer.subscription.resumed"):
            return [BillingEvent(identity, "subscription", reference)]
        if kind == "invoice.payment_failed":
            invoice = plain(await self.client.v1.invoices.retrieve_async(reference))
            if invoice.get("livemode") is False and invoice.get("billing_reason") == "subscription_update":
                return []
            subscription = object_id(((invoice.get("parent") or {}).get("subscription_details") or {}).get("subscription"))
            return [BillingEvent(identity, "subscription", subscription)] if subscription else []
        if kind in ("checkout.session.completed", "checkout.session.async_payment_succeeded", "checkout.session.expired"):
            session = plain(await self.client.v1.checkout.sessions.retrieve_async(reference))
            if kind == "checkout.session.expired" and session.get("status") == "expired":
                return [BillingEvent(identity, "expired", reference)]
            if session.get("mode") != "subscription" or session.get("payment_status") != "paid":
                return []
            invoice = object_id(session.get("invoice"))
            if not invoice and session.get("subscription"):
                current = await self.subscription(object_id(session["subscription"]))
                invoice = object_id(current.get("latest_invoice"))
            return [BillingEvent(identity, "paid", invoice)] if invoice else []
        if kind in ("charge.refunded", "charge.dispute.created"):
            if kind == "charge.refunded":
                charge = plain(await self.client.v1.charges.retrieve_async(reference))
                if charge.get("amount_refunded", 0) <= 0:
                    return []
                payment = object_id(charge.get("payment_intent"))
            else:
                dispute = plain(await self.client.v1.disputes.retrieve_async(reference))
                payment = object_id(dispute.get("payment_intent"))
            if not payment:
                raise HTTPException(409, "Payment review requires reconciliation.")
            invoice = await self.invoice_for_payment(payment)
            return [BillingEvent(identity, "review", invoice, "refund" if kind == "charge.refunded" else "dispute")]
        return []
