import base64
from datetime import timedelta
from hashlib import sha256
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from pydantic import SecretStr

from app.config import settings
from app.services import browserstack_connections, project_execution_devices
from app.services.automated_executions import utcnow
from app.services.secrets.environment_secrets import public_environment


class ExecutionOptionsTest(unittest.IsolatedAsyncioTestCase):
    async def test_device_token_is_hidden_and_bound_to_project_and_environment(self):
        device_id = "a" * 32
        secret = "b" * 43
        device = {"id": device_id, "hash": sha256(secret.encode()).hexdigest(), "owner": "admin",
                  "expires_at": utcnow() + timedelta(days=20)}
        env = {"project_id": "PRJ001", "env_id": "ENV001", "execution_device": device}
        collection = SimpleNamespace(find_one=AsyncMock(return_value=env),
                                     update_one=AsyncMock(return_value=SimpleNamespace(matched_count=1)))
        with (patch.object(settings, "project_automation_byo", True),
              patch.object(project_execution_devices, "require_available")):
            result = await project_execution_devices.authenticate({"environments": collection}, "PRJ001", "ENV001",
                f"Bearer {device_id}.{secret}")
        scope = collection.find_one.await_args.args[0]
        self.assertEqual(scope["project_id"], "PRJ001")
        self.assertEqual(scope["env_id"], "ENV001")
        self.assertEqual(result["owner"], "admin")
        self.assertNotIn("execution_device", public_environment(env))
        self.assertEqual(project_execution_devices.scope_for("PRJ001", "ENV001", result)["dispatch_requested_by"], "admin")

    async def test_device_renews_when_active_and_owner_is_still_a_project_admin(self):
        device_id, secret = "a" * 32, "b" * 43
        now = utcnow()
        device = {"id": device_id, "hash": sha256(secret.encode()).hexdigest(), "owner": "admin",
                  "expires_at": now + timedelta(days=1)}
        environments = SimpleNamespace(find_one=AsyncMock(return_value={"execution_device": device}),
                                       update_one=AsyncMock(return_value=SimpleNamespace(matched_count=1)))
        memberships = SimpleNamespace(find_one=AsyncMock(return_value={"_id": "membership"}))
        database = {"environments": environments, "project_memberships": memberships}
        with (patch.object(settings, "project_automation_byo", True),
              patch.object(project_execution_devices, "require_available"),
              patch("app.services.automated_executions.utcnow", return_value=now)):
            await project_execution_devices.authenticate(database, "PRJ001", "ENV001", f"Bearer {device_id}.{secret}")
            fields = environments.update_one.await_args.args[1]["$set"]
            self.assertEqual(fields["execution_device.expires_at"], now + timedelta(days=30))
            memberships.find_one.assert_awaited_once_with(
                {"project_id": "PRJ001", "user_id": "admin", "role": "ADMIN", "status": "ACTIVE"}, {"_id": 1})
            memberships.find_one.return_value = None
            with self.assertRaises(HTTPException) as rejected:
                await project_execution_devices.authenticate(database, "PRJ001", "ENV001", f"Bearer {device_id}.{secret}")
            self.assertEqual(rejected.exception.status_code, 403)
            self.assertEqual(environments.update_one.await_count, 1)

    async def test_browserstack_credentials_are_encrypted_and_pinned_by_revision(self):
        account = {"_id": "ACC_example"}
        collection = SimpleNamespace(update_one=AsyncMock(return_value=SimpleNamespace(matched_count=1)))
        credentials = SimpleNamespace(username="test-user", access_key=SecretStr("test-key"))
        with (patch.object(settings, "project_automation_byo", True),
              patch.object(settings, "environment_secret_master_key", base64.urlsafe_b64encode(b"a" * 32).decode()),
              patch.object(browserstack_connections, "require_available"),
              patch.object(browserstack_connections, "require_project_admin",
                           return_value=({"account_id": account["_id"]}, {})),
              patch.object(browserstack_connections.CustomerAccounts, "admin", return_value=account)):
            await browserstack_connections.save_connection({"customer_accounts": collection}, "PRJ001", {}, credentials)
            saved = collection.update_one.await_args.args[1]["$set"]["browserstack_connection"]
            self.assertNotIn("test-key", str(saved))
            account["browserstack_connection"] = saved
            with patch.object(browserstack_connections, "project_account", return_value=account):
                with self.assertRaises(HTTPException):
                    await browserstack_connections.provider_credentials({}, "PRJ001", "old-revision")
                self.assertEqual(await browserstack_connections.provider_credentials({}, "PRJ001", saved["revision"]),
                                 {"username": "test-user", "access_key": "test-key"})
