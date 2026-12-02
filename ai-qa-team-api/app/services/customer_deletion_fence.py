"""Mongo admission fence shared by requests on every participating API instance."""
from contextlib import asynccontextmanager
import re
from uuid import uuid4

from pymongo.errors import PyMongoError
from pymongo.write_concern import WriteConcern
from starlette.responses import JSONResponse


FENCE = "customer_deletion_maintenance"
FENCE_ID = "api"


class WritesPaused(Exception):
    pass


def fence_collection(database):
    return database[FENCE].with_options(write_concern=WriteConcern("majority"))


@asynccontextmanager
async def writer(database):
    fence = fence_collection(database)
    admission = uuid4().hex
    try:
        result = await fence.update_one({"_id": FENCE_ID, "mode": "open"}, {"$push": {"admitted": admission}})
    except PyMongoError:
        raise WritesPaused from None
    if result.matched_count != 1:
        raise WritesPaused
    # An interrupted request may still have a Mongo operation in progress. The
    # admission survives exceptions, cancellation, and process death for reconciliation.
    yield
    await fence.update_one({"_id": FENCE_ID}, {"$pull": {"admitted": admission}})


async def maintenance_status(database):
    saved = await database[FENCE].find_one({"_id": FENCE_ID}, {"mode": 1, "window": 1, "admitted": 1})
    if not saved:
        return {"mode": "uninitialized", "in_flight": 0}
    return {"mode": saved["mode"], "in_flight": len(saved["admitted"])}


class CustomerDeletionFence:
    def __init__(self, app, *, database):
        self.app = app
        self.database = database

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or self.exempt(scope["method"], scope["path"]):
            await self.app(scope, receive, send)
            return
        try:
            async with writer(self.database):
                # A raw ASGI wrapper includes streamed responses and background tasks.
                await self.app(scope, receive, send)
        except WritesPaused:
            await JSONResponse({"detail": "Account maintenance is in progress."}, status_code=503)(scope, receive, send)

    @staticmethod
    def exempt(method, path):
        if method == "OPTIONS" or (method == "GET" and path in ("/", "/health", "/features", "/platform-admin/customers")):
            return True
        return method in ("GET", "DELETE") and bool(re.fullmatch(r"/platform-admin/customers/[^/]+/deletion", path))
