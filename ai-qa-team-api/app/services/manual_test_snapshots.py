"""Private, user-reviewed screenshot evidence for executions and saved results."""
from base64 import b64decode, b64encode
from binascii import Error as Base64Error
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO

from fastapi import HTTPException
from PIL import Image
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.services.approved_visual_run import digest

COLLECTION = "manual_test_snapshots"
MAX_BYTES = 2 * 1024 * 1024
MAX_IMAGES = 3
MAX_AUTOMATIC_BASE64 = 32_768
IMAGE_FORMATS = {"image/png": "PNG", "image/jpeg": "JPEG"}


def sanitize_snapshot(data, media_type):
    image_format = IMAGE_FORMATS[media_type]
    output = BytesIO()
    try:
        with Image.open(BytesIO(data), formats=[image_format]) as image:
            if image.width * image.height > 12_000_000 or getattr(image, "n_frames", 1) != 1:
                raise ValueError("Unsupported image dimensions or frame count")
            # Rebuild from pixels so EXIF, comments and other file metadata are discarded.
            pixels = image.convert("RGBA" if image_format == "PNG" else "RGB")
            pixels.info.clear()
            pixels.save(output, format=image_format)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise HTTPException(422, "Upload a valid single-frame PNG or JPEG of up to 12 megapixels.") from None
    if output.tell() > MAX_BYTES:
        raise HTTPException(413, "The processed screenshot is larger than 2 MB.")
    return output.getvalue(), pixels.width, pixels.height


def automatic_snapshot(item, checks):
    if not isinstance(item, dict):
        return None
    step, png = item.get("step"), item.get("png")
    if (not isinstance(step, str) or not step.startswith("step:") or checks.get(step) != "failed"
            or not isinstance(png, str) or not 0 < len(png) <= MAX_AUTOMATIC_BASE64):
        return None
    try:
        data, width, height = sanitize_snapshot(b64decode(png, validate=True), "image/png")
    except (Base64Error, ValueError, HTTPException):
        return None
    if len(data) > MAX_AUTOMATIC_BASE64 or width > 400 or height > 100:
        return None
    return {"snapshot_id": sha256(f"automatic:{step}:".encode() + data).hexdigest(), "media_type": "image/png", "size_bytes": len(data),
            "width": width, "height": height, "uploaded_at": datetime.now(timezone.utc).isoformat(),
            "source": "automatic", "step": step, "data": data}


class ManualTestSnapshots:
    def __init__(self, database, project_id, execution_id, run_id, case_id=None):
        self.db = database
        self.scope = {"project_id": project_id, "execution_id": execution_id, "run_id": run_id}
        self.case_id = case_id
        self.automatic = None
        if case_id is not None:
            self.scope["case_id"] = case_id
        self.target = {"_id": digest(self.scope), **self.scope}
        self.collection = database[COLLECTION]

    async def check_parent(self):
        execution = {key: self.scope[key] for key in ("project_id", "execution_id")}
        if self.case_id is not None:
            parent = await self.db["manual_test_executions"].find_one(
                {**execution, "manifest.mode": "automated", "lifecycle": "completed"},
                {"manifest.cases.testcase_id": 1, "case_runs.verdict": 1, "case_runs.automatic_snapshot": 1,
                 "dispatch_requested_by": 1},
            )
            if parent and parent.get("dispatch_requested_by"):
                for case, result in zip(parent["manifest"]["cases"], parent["case_runs"]):
                    if case["testcase_id"] == self.case_id and result.get("verdict") in {"failed", "blocked", "needs_review"}:
                        self.automatic = result.get("automatic_snapshot")
                        return
            raise HTTPException(404, "Automated case result not found in this execution.")
        parent = await self.db["manual_test_executions"].find_one(execution, {"_id": 1, "manifest.mode": 1})
        if not parent or parent.get("manifest", {}).get("mode") == "automated":
            raise HTTPException(404, "Manual execution not found in this project.")
        if self.scope["run_id"] and not await self.db["test_results"].find_one(
            {**self.scope, "mode": "manual", "lifecycle": {"$in": ["completed", "cancelled"]}}, {"_id": 1}
        ):
            raise HTTPException(404, "Saved result not found in this execution.")

    async def list(self):
        document = await self.collection.find_one(self.target, {"_id": 0, "items.data": 0})
        items = document["items"] if document else []
        if self.automatic:
            return [{key: value for key, value in self.automatic.items() if key != "data"}, *items]
        return items

    async def add(self, data, media_type):
        data, width, height = sanitize_snapshot(data, media_type)
        execution = {key: self.scope[key] for key in ("project_id", "execution_id")}
        if self.case_id is None:
            locked = await self.db["manual_test_executions"].find_one_and_update(
                {**execution, "manifest.mode": "manual"}, {"$set": {"mode_locked": True}}, return_document=ReturnDocument.AFTER)
            if not locked:
                raise HTTPException(409, "The execution mode changed. Refresh before attaching evidence.")
        else:
            await self.check_parent()
        snapshot_id = sha256(data).hexdigest()
        metadata = {
            "snapshot_id": snapshot_id, "media_type": media_type, "size_bytes": len(data),
            "width": width, "height": height, "uploaded_at": datetime.now(timezone.utc).isoformat(),
        }
        try:
            await self.collection.update_one(self.target, {"$setOnInsert": {"items": []}}, upsert=True)
        except DuplicateKeyError:
            # Another upload initialized this scope between the upsert's read and write.
            pass
        updated = await self.collection.update_one(
            {**self.target, "items.snapshot_id": {"$ne": snapshot_id}, f"items.{MAX_IMAGES - 1}": {"$exists": False}},
            {"$push": {"items": {**metadata, "data": data}}},
        )
        if updated.modified_count:
            return metadata
        document = await self.collection.find_one(self.target, {"_id": 0, "items.data": 0})
        for item in document["items"] if document else []:
            if item["snapshot_id"] == snapshot_id:
                return item
        raise HTTPException(409, f"Each execution or saved result supports up to {MAX_IMAGES} snapshots.")

    async def image(self, snapshot_id):
        if self.automatic and self.automatic["snapshot_id"] == snapshot_id:
            return {"media_type": self.automatic["media_type"], "base64": b64encode(self.automatic["data"]).decode("ascii")}
        document = await self.collection.find_one(
            {**self.target, "items.snapshot_id": snapshot_id}, {"_id": 0, "items.$": 1},
        )
        if not document:
            raise HTTPException(404, "Snapshot not found.")
        item = document["items"][0]
        return {"media_type": item["media_type"], "base64": b64encode(item["data"]).decode("ascii")}
