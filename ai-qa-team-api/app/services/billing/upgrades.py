"""Sandbox-only, quoted Team-to-Business subscription updates."""
from datetime import datetime, timezone
from decimal import Decimal
import logging
import re
from uuid import uuid4

from fastapi import HTTPException

from app.config import settings
from app.services.account_entitlements import entitlement_limits
from app.services.billing.configuration import require_configuration
from app.services.billing.service import BillingService, scheduled_cancel_date, timestamp
from app.services.resource_quota import ResourceQuota, fingerprint


QUOTE_SECONDS = 300
IN_FLIGHT = ("SUBMITTING", "AWAITING_PAYMENT", "UNKNOWN")
logger = logging.getLogger(__name__)


def reject_invoice(check, *, preview):
    # Record only the failed check, never the provider payload or customer data.
    logger.warning("Stripe upgrade %s rejected: %s", "quote" if preview else "invoice", check)
    raise HTTPException(409, f"The upgrade invoice requires billing review ({check}).")


def provider_id(value):
    return value.get("id") if isinstance(value, dict) else value


def can_upgrade(account):
    subscription, billing = account.get("subscription", {}), account.get("billing", {})
    paid_until = billing.get("paid_until")
    return bool(settings.features.billing_plan_upgrades and settings.billing.mode == "test"
        and subscription.get("plan") == "team" and subscription.get("status") == "active"
        and subscription.get("entitlement_version") == 2 and subscription.get("ai_allowance_version") == 1
        and billing.get("provider") == "stripe" and billing.get("status") == "active"
        and billing.get("livemode") is False and billing.get("subscription_id")
        and type(paid_until) is int and paid_until > timestamp() and not scheduled_cancel_date(billing))


def is_single_unit(line):
    quantity = line.get("quantity")
    if quantity is not None and (type(quantity) is not int or quantity != 1):
        return False
    precise = line.get("quantity_decimal")
    if precise is None:
        return quantity == 1
    if isinstance(precise, Decimal):
        return precise.is_finite() and precise == 1
    return isinstance(precise, str) and re.fullmatch(r"1(?:\.0+)?", precise) is not None


def exclusive_tax_amount(taxes, *, preview):
    if any(tax.get("tax_behavior") != "exclusive" or type(tax.get("amount")) is not int for tax in taxes):
        reject_invoice("unsupported Stripe tax details", preview=preview)
    return sum(tax["amount"] for tax in taxes)


def proration(invoice, upgrade, *, preview=False):
    lines = invoice.get("lines") or {}
    amounts = {}
    renewal = 0
    proration_tax = renewal_tax = 0
    for line in lines.get("data", []):
        price = provider_id(((line.get("pricing") or {}).get("price_details") or {}).get("price"))
        parent = line.get("parent") or {}
        details = parent.get("subscription_item_details") or parent.get("invoice_item_details") or {}
        subscription = provider_id(details.get("subscription"))
        item = provider_id(details.get("subscription_item"))
        if (subscription not in (None, upgrade["subscription_id"]) or item not in (None, upgrade["item_id"])
                or parent.get("invoice_item_details") and not parent.get("subscription_item_details")
                and subscription != upgrade["subscription_id"]):
            reject_invoice("subscription line ownership", preview=preview)
        period = line.get("period") or {}
        amount = line.get("amount")
        if not is_single_unit(line) or type(amount) is not int:
            reject_invoice("line quantity or amount", preview=preview)
        if line.get("discount_amounts") or line.get("pretax_credit_amounts"):
            reject_invoice("unsupported discounts or credits", preview=preview)
        tax = exclusive_tax_amount(line.get("taxes") or [], preview=preview)
        if (preview and not renewal and details.get("proration") is False and price == upgrade["price_id"]
                and amount == upgrade["monthly_cents"]
                and period.get("start") == upgrade["renews_at"] and (period.get("end") or 0) > upgrade["renews_at"]):
            renewal = amount
            renewal_tax = tax
            continue
        if price not in (upgrade["old_price_id"], upgrade["price_id"]) or price in amounts or details.get("proration") is not True:
            reject_invoice("unexpected invoice lines", preview=preview)
        if period.get("start") != upgrade["proration_date"] or period.get("end") != upgrade["renews_at"]:
            reject_invoice("proration dates", preview=preview)
        amounts[price] = amount
        proration_tax += tax
    subtotal = sum(amounts.values())
    if lines.get("has_more") or set(amounts) != {upgrade["old_price_id"], upgrade["price_id"]}:
        reject_invoice("missing or extra proration lines", preview=preview)
    if (invoice.get("currency") != "usd" or invoice.get("livemode") is not False
            or provider_id(invoice.get("customer")) != upgrade["customer_id"]):
        reject_invoice("invoice customer, currency or environment", preview=preview)
    if (amounts[upgrade["old_price_id"]] > 0 or amounts[upgrade["price_id"]] <= 0
            or not 0 < subtotal <= upgrade["monthly_cents"] - upgrade["old_monthly_cents"]
            or subtotal + proration_tax < 50):
        reject_invoice("prorated charge outside supported bounds", preview=preview)
    tax_rows = invoice.get("total_taxes") or []
    if tax_rows or any(line.get("taxes") for line in lines["data"]):
        automatic = invoice.get("automatic_tax") or {}
        if (automatic.get("enabled") is not True or automatic.get("status") != "complete"
                or exclusive_tax_amount(tax_rows, preview=preview) != proration_tax + renewal_tax
                or invoice.get("total_excluding_tax") != subtotal + renewal):
            reject_invoice("Stripe tax totals differ from the invoice lines", preview=preview)
    if (invoice.get("total_discount_amounts") or invoice.get("total_pretax_credit_amounts")
            or invoice.get("amount_shipping") not in (None, 0)):
        reject_invoice("unsupported invoice adjustments", preview=preview)
    total = subtotal + renewal + proration_tax + renewal_tax
    if invoice.get("subtotal") != subtotal + renewal or invoice.get("total") != total or invoice.get("amount_due") != total:
        reject_invoice("invoice totals differ from the proration", preview=preview)
    return subtotal + proration_tax


class PlanUpgrades:
    def __init__(self, db, provider):
        self.db = db
        self.provider = provider
        self.operations = db["billing_plan_upgrades"]
        self.quota = ResourceQuota(db)
        self.billing = BillingService(db, provider)

    async def status(self, account):
        billing = account.get("billing", {})
        active = await self.operations.find_one({"_id": billing.get("subscription_id"),
            "account_id": account["_id"], "state": {"$in": list(IN_FLIGHT)}}) if billing.get("livemode") is False and billing.get("subscription_id") else None
        return {"upgrade_available": can_upgrade(account) and active is None,
            "upgrade_pending": active["state"] if active else None,
            "cancel_at_period_end": bool(billing.get("cancel_at_period_end"))}

    async def verified_team(self, account):
        if not can_upgrade(account):
            raise HTTPException(409, "This Team subscription is not eligible for an upgrade.")
        config = require_configuration()
        control = await self.db["ai_spend_control"].find_one({"_id": "managed", "initialized": True,
            "halted": False, "cutover_id": settings.managed_spend.cutover_id})
        if not control:
            raise HTTPException(503, "Managed AI spend cutover requires review.")
        billing = account["billing"]
        binding = await self.db["billing_subscriptions"].find_one({"_id": billing["subscription_id"],
            "account_id": account["_id"], "provider": self.provider.name, "livemode": False, "plan": "team"})
        if not binding or binding["price_id"] != config.stripe_price_ids["team"]:
            raise HTTPException(409, "The existing subscription requires billing review.")
        current = await self.provider.subscription(binding["provider_subscription_id"])
        items = current.get("items") or {}
        latest_invoice = provider_id(current.get("latest_invoice"))
        known_invoice = latest_invoice == billing.get("latest_paid_invoice")
        if latest_invoice and not known_invoice:
            prior = await self.operations.find_one({"_id": binding["_id"], "account_id": account["_id"]})
            known_invoice = bool(prior and prior.get("previous_paid_invoice") == billing.get("latest_paid_invoice")
                and (prior["state"] == "EXPIRED" and prior.get("invoice_id") == latest_invoice
                    or prior["state"] == "QUOTED" and prior["previous_invoice"] == latest_invoice))
        if (current.get("status") != "active" or current.get("livemode") is not False
                or provider_id(current.get("customer")) != binding["customer_id"]
                or current.get("collection_method") != "charge_automatically" or current.get("pending_update")
                or current.get("cancel_at_period_end") or current.get("cancel_at") or current.get("schedule")
                or not latest_invoice or not known_invoice
                or items.get("has_more") or len(items.get("data", [])) != 1):
            raise HTTPException(409, "The current Stripe subscription requires billing review.")
        item = items["data"][0]
        if (not item.get("id") or provider_id(item.get("price")) != binding["price_id"] or item.get("quantity") != 1
                or item.get("current_period_end") != billing["paid_until"]):
            raise HTTPException(409, "The current Stripe subscription item requires billing review.")
        price_id = config.stripe_price_ids["business"]
        price = await self.provider.price(price_id)
        recurring = price.get("recurring") or {}
        monthly_cents = settings.pricing.business.monthly_usd * 100
        if (price.get("livemode") is not False or price.get("active") is not True or price.get("currency") != "usd"
                or price.get("type") != "recurring" or price.get("unit_amount") != monthly_cents
                or recurring.get("interval") != "month" or recurring.get("interval_count") != 1
                or monthly_cents <= binding["monthly_cents"] or price_id == binding["price_id"]):
            raise HTTPException(409, "The Business price requires billing review.")
        return {"_id": binding["_id"], "account_id": account["_id"], "subscription_id": binding["provider_subscription_id"],
            "customer_id": binding["customer_id"], "item_id": item["id"], "old_price_id": binding["price_id"],
            "price_id": price_id, "monthly_cents": monthly_cents, "old_monthly_cents": binding["monthly_cents"],
            "renews_at": item["current_period_end"],
            "previous_invoice": latest_invoice, "previous_paid_invoice": billing["latest_paid_invoice"],
            "limits": entitlement_limits(account["subscription"], "business")}

    async def quote(self, account, user):
        upgrade = await self.verified_team(account)
        now = timestamp()
        if upgrade["renews_at"] <= now + QUOTE_SECONDS:
            raise HTTPException(409, "Wait for the current renewal to finish before upgrading.")
        upgrade.update(quote_id=uuid4().hex, actor_id=str(user["_id"]), proration_date=now,
            expires_at=now + QUOTE_SECONDS, state="QUOTED")
        invoice = await self.provider.preview_upgrade(upgrade["subscription_id"], upgrade["item_id"], upgrade["price_id"], now)
        upgrade["amount_due"] = proration(invoice, upgrade, preview=True)

        async def save(session):
            await self.billing.fence(upgrade["_id"], session)
            existing = await self.operations.find_one({"_id": upgrade["_id"]}, session=session)
            if existing and existing["state"] not in ("QUOTED", "EXPIRED"):
                raise HTTPException(409, "Finish or review the saved upgrade before requesting another quote.")
            await self.operations.replace_one({"_id": upgrade["_id"]}, upgrade, upsert=True, session=session)

        await self.quota.transaction(save)
        return {key: upgrade[key] for key in ("quote_id", "amount_due", "monthly_cents", "renews_at", "expires_at")}

    async def confirm(self, account, user, quote_id):
        binding_id = account.get("billing", {}).get("subscription_id")
        quote = await self.operations.find_one({"_id": binding_id, "account_id": account["_id"],
            "quote_id": quote_id, "actor_id": str(user["_id"]), "state": "QUOTED"})
        if not quote or quote["expires_at"] <= timestamp():
            raise HTTPException(409, "The quote is no longer available. Request a fresh quote.")
        current = await self.verified_team(account)
        if any(quote[key] != value for key, value in current.items()):
            raise HTTPException(409, "The subscription changed. Request a fresh quote.")
        invoice = await self.provider.preview_upgrade(quote["subscription_id"], quote["item_id"], quote["price_id"], quote["proration_date"])
        if proration(invoice, quote, preview=True) != quote["amount_due"] or quote["expires_at"] <= timestamp():
            raise HTTPException(409, "The upgrade amount changed. Request a fresh quote.")

        async def reserve(session):
            await self.billing.fence(binding_id, session)
            existing = await self.db["customer_accounts"].find_one({"_id": account["_id"], "status": "ACTIVE",
                "billing_version": 1, "billing.subscription_id": binding_id}, session=session)
            if not existing or not can_upgrade(existing) or existing["billing"].get("latest_paid_invoice") != quote["previous_paid_invoice"]:
                raise HTTPException(409, "The subscription changed. Review its current status.")
            claim = await self.operations.update_one({"_id": binding_id, "quote_id": quote_id, "state": "QUOTED",
                "expires_at": {"$gt": timestamp()}}, {"$set": {"state": "SUBMITTING"}}, session=session)
            if not claim.modified_count:
                raise HTTPException(409, "The upgrade is already in progress or the quote expired.")

        await self.quota.transaction(reserve)
        try:
            subscription = await self.provider.submit_upgrade(quote)
            invoice_id = provider_id(subscription.get("latest_invoice"))
            if (not invoice_id or invoice_id == quote["previous_invoice"] or subscription.get("id") != quote["subscription_id"]
                    or subscription.get("livemode") is not False or provider_id(subscription.get("customer")) != quote["customer_id"]):
                raise ValueError("No upgrade invoice returned")
            await self.operations.update_one({"_id": binding_id, "quote_id": quote_id, "state": "SUBMITTING"},
                {"$set": {"state": "AWAITING_PAYMENT", "invoice_id": invoice_id}})
        except Exception:
            await self.operations.update_one({"_id": binding_id, "quote_id": quote_id, "state": "SUBMITTING"},
                {"$set": {"state": "UNKNOWN"}})
            raise HTTPException(502, "The upgrade requires review. Refresh billing status before continuing.") from None
        return await self.payment(account)

    @staticmethod
    def invoice_matches(invoice, upgrade):
        parent = (invoice.get("parent") or {}).get("subscription_details") or {}
        if (invoice.get("billing_reason") != "subscription_update" or invoice.get("id") == upgrade["previous_invoice"]
                or provider_id(parent.get("subscription")) != upgrade["subscription_id"]):
            raise HTTPException(409, "The invoice does not match the saved upgrade.")
        return proration(invoice, upgrade)

    async def payment(self, account):
        operation = await self.operations.find_one({"_id": account.get("billing", {}).get("subscription_id"),
            "account_id": account["_id"], "state": "AWAITING_PAYMENT"})
        if not operation:
            return {"payment_url": None}
        invoice = await self.provider.invoice(operation["invoice_id"])
        if invoice.get("id") != operation["invoice_id"] or self.invoice_matches(invoice, operation) != operation["amount_due"]:
            raise HTTPException(409, "The invoice does not match the saved upgrade.")
        if invoice.get("status") == "void":
            await self.operations.update_one({"_id": operation["_id"], "quote_id": operation["quote_id"], "state": "AWAITING_PAYMENT"},
                {"$set": {"state": "EXPIRED"}})
        return {"payment_url": self.provider.upgrade_payment_url(invoice)}

    async def paid(self, event_id, invoice_id):
        invoice = await self.provider.invoice(invoice_id)
        if invoice.get("livemode") is not False or invoice.get("status") != "paid":
            return
        parent = (invoice.get("parent") or {}).get("subscription_details") or {}
        subscription_id = provider_id(parent.get("subscription"))
        binding_id = fingerprint([self.provider.name, False, subscription_id])
        upgrade = await self.operations.find_one({"_id": binding_id})
        if not upgrade or upgrade["state"] == "QUOTED" or invoice_id == upgrade["previous_invoice"]:
            return
        if upgrade.get("invoice_id") != invoice_id:
            if upgrade["state"] in ("SUBMITTING", "UNKNOWN"):
                raise HTTPException(503, "The upgrade invoice is awaiting reconciliation.")
            return
        if upgrade["state"] == "APPLIED":
            return
        if (upgrade["state"] != "AWAITING_PAYMENT" or self.invoice_matches(invoice, upgrade) != upgrade["amount_due"]
                or invoice.get("amount_paid") != upgrade["amount_due"] or invoice.get("amount_remaining") != 0):
            raise HTTPException(409, "The paid upgrade invoice requires billing review.")
        subscription = await self.provider.subscription(subscription_id)
        items = subscription.get("items") or {}
        rows = items.get("data", [])
        if (subscription.get("livemode") is not False or subscription.get("status") != "active" or subscription.get("pending_update")
                or provider_id(subscription.get("customer")) != upgrade["customer_id"] or items.get("has_more") or len(rows) != 1
                or rows[0].get("id") != upgrade["item_id"] or provider_id(rows[0].get("price")) != upgrade["price_id"]
                or rows[0].get("quantity") != 1 or rows[0].get("current_period_end") != upgrade["renews_at"]):
            raise HTTPException(503, "The paid upgrade has not been confirmed by Stripe.")
        receipt_id = fingerprint([self.provider.name, False, invoice_id])

        async def apply(session):
            await self.billing.fence(binding_id, session)
            await self.billing.fence(receipt_id, session)
            if await self.db["billing_payment_receipts"].find_one({"_id": receipt_id}, session=session):
                return
            if (await self.db["billing_subscription_stops"].find_one({"_id": binding_id}, session=session)
                    or await self.db["billing_invoice_reviews"].find_one({"_id": receipt_id}, session=session)):
                raise HTTPException(409, "The subscription or payment requires billing review.")
            account = await self.db["customer_accounts"].find_one({"_id": upgrade["account_id"], "status": "ACTIVE", "billing_version": 1,
                "billing.subscription_id": binding_id, "billing.customer_id": upgrade["customer_id"], "billing.status": "active",
                "subscription.plan": "team", "subscription.entitlement_version": 2, "subscription.ai_allowance_version": 1}, session=session)
            if (not account or account["billing"].get("paid_until") != upgrade["renews_at"]
                    or account["billing"].get("latest_paid_invoice") != upgrade["previous_paid_invoice"]):
                raise HTTPException(409, "The account subscription changed. Review the upgrade.")
            binding = await self.db["billing_subscriptions"].update_one({"_id": binding_id, "account_id": account["_id"],
                "plan": "team", "price_id": upgrade["old_price_id"]},
                {"$set": {"plan": "business", "price_id": upgrade["price_id"], "limits": upgrade["limits"],
                    "monthly_cents": upgrade["monthly_cents"]}}, session=session)
            if not binding.modified_count:
                raise HTTPException(409, "The subscription binding requires billing review.")
            await self.db["customer_accounts"].update_one({"_id": account["_id"]}, {"$set": {"subscription.plan": "business",
                "subscription.limits": upgrade["limits"], "billing.latest_paid_invoice": invoice_id}}, session=session)
            await self.db["billing_payment_receipts"].insert_one({"_id": receipt_id, "account_id": account["_id"], "event_id": event_id,
                "binding_id": binding_id, "invoice": {"invoice_id": invoice_id, "amount_paid": upgrade["amount_due"], "currency": "usd",
                    "reason": "subscription_update"}, "before_plan": "team", "at": datetime.now(timezone.utc)}, session=session)
            await self.operations.update_one({"_id": binding_id, "quote_id": upgrade["quote_id"], "state": "AWAITING_PAYMENT"},
                {"$set": {"state": "APPLIED"}}, session=session)

        await self.quota.transaction(apply)
