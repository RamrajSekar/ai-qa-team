from fastapi import APIRouter
from app.db.connection import db

router = APIRouter(tags=["Health"])

@router.get("/health")
async def health_check():
    try:
        # Try running a lightweight DB command
        await db.command("ping")
        return {"status": "ok", "db": "connected"}
    except Exception as e:
        return {"status": "error", "db": f"failed: {str(e)}"}


@router.get("/internal/preview-billing/price-check", include_in_schema=False)
async def preview_billing_price_check():
    import stripe
    from app.config import settings
    from app.services.billing.registry import billing_providers

    if db.name != "ai_qa_billing_preview" or settings.billing.mode != "test":
        return {"available": False}
    try:
        async with billing_providers.active("stripe") as provider:
            price = await provider.price(settings.billing.stripe_price_ids["team"])
        return {"available": price.get("livemode") is False and price.get("active") is True}
    except stripe.AuthenticationError:
        return {"available": False, "reason": "sandbox_key_rejected"}
    except stripe.PermissionError:
        return {"available": False, "reason": "stripe_price_access_denied"}
    except stripe.InvalidRequestError as exc:
        return {"available": False, "reason": "sandbox_price_not_found" if exc.code == "resource_missing" else "stripe_api_request_rejected"}
    except stripe.APIConnectionError:
        return {"available": False, "reason": "stripe_connection_failed"}
    except Exception as exc:
        return {"available": False, "reason": type(exc).__name__}
