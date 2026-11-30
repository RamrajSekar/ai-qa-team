from motor.motor_asyncio import AsyncIOMotorClient
from app.config import settings
import certifi
import ssl
import os

if os.environ.get("VERCEL_ENV") != "preview" or settings.mongo_db != "ai_qa_billing_preview":
    raise RuntimeError("Billing sandbox requires the dedicated Preview database.")

# Checkout qualification does not use Managed AI credentials.
settings.openai_api_key = None
os.environ.pop("OPENAI_API_KEY", None)

tls_config = ssl.SSLContext(ssl.PROTOCOL_TLSv1_2)
tls_config.load_verify_locations(certifi.where())

client = AsyncIOMotorClient(settings.mongo_uri,tls=True,tlsCAFile=settings.mongo_tls_ca_file or certifi.where(),)
db = client[settings.mongo_db]
