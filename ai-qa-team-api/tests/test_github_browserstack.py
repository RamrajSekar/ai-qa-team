from time import time
from base64 import b64encode
from io import BytesIO
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
import httpx
import jwt
from PIL import Image
from pydantic import SecretStr

from app.routes.test_result_routes import GithubBrowserReport
from app.services import github_browserstack as hosted


class HostedIdentityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def verify(self, **changes):
        now = int(time())
        ref = "refs/heads/dev"
        claims = {"iss": hosted.ISSUER, "aud": hosted.AUDIENCE, "iat": now, "nbf": now - 1, "exp": now + 60,
                  "sub": "worker", "repository": hosted.REPOSITORY, "repository_id": "12",
                  "workflow_ref": f"{hosted.REPOSITORY}/{hosted.WORKFLOW}@{ref}", "ref": ref,
                  "event_name": "workflow_dispatch", "runner_environment": "github-hosted",
                  "run_attempt": "1", "run_id": "123", **changes}
        token = jwt.encode(claims, self.key, algorithm="RS256")
        with (patch.object(hosted, "require_available"), patch.object(hosted, "configured", return_value=True),
              patch.object(hosted.settings, "github_browserstack_repository_id", 12),
              patch.object(hosted.settings, "github_browserstack_ref", "dev"),
              patch.object(hosted.KEYS, "get_signing_key_from_jwt",
                           return_value=SimpleNamespace(key=self.key.public_key()))):
            return hosted.verified_run("PRJ", f"Bearer {token}")

    def test_only_the_first_attempt_on_the_configured_workflow_is_trusted(self):
        self.assertEqual(self.verify(), "123")
        for claims in ({"repository_id": "13"}, {"ref": "refs/heads/main"}, {"workflow_ref": "other.yml"},
                       {"event_name": "pull_request"}, {"run_attempt": "2"}, {"aud": "another-service"},
                       {"runner_environment": "self-hosted"}):
            with self.subTest(claims=claims), self.assertRaises(HTTPException):
                self.verify(**claims)


class HostedExecutionTest(unittest.IsolatedAsyncioTestCase):
    async def test_dispatch_accepts_pem_with_preserved_or_flattened_line_breaks(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                serialization.NoEncryption()).decode()

        async def respond(request):
            if request.url.path.endswith("/access_tokens"):
                token = request.headers["Authorization"].removeprefix("Bearer ")
                claims = jwt.decode(token, key.public_key(), algorithms=["RS256"])
                self.assertEqual(claims["iss"], "123")
                return httpx.Response(201, json={"token": "installation-token"})
            self.assertTrue(request.url.path.endswith("/dispatches"))
            self.assertEqual(request.headers["Authorization"], "Bearer installation-token")
            return httpx.Response(200, json={"workflow_run_id": 456})

        client_class = httpx.AsyncClient
        for value in (pem, pem.replace("\n", r"\n"), pem.replace("\n", "")):
            with (patch.object(hosted.settings, "github_browserstack_private_key", SecretStr(value)),
                  patch.object(hosted.settings, "github_browserstack_app_id", "123"),
                  patch.object(hosted.httpx, "AsyncClient", side_effect=lambda **kwargs: client_class(
                      transport=httpx.MockTransport(respond), **kwargs))):
                self.assertEqual(await hosted.dispatch("PRJ", "execution"), "456")

    async def test_remote_snapshot_requires_opt_in_failure_and_non_login_step(self):
        image = BytesIO()
        Image.new("RGB", (10, 10), "white").save(image, format="PNG")
        png = b64encode(image.getvalue()).decode()
        for binding in ("github_run_id", "device_dispatch"):
            for enabled, action, verdict, expected in (
                (True, "click", "failed", True),
                (False, "click", "failed", False),
                (True, "sign_in", "failed", False),
                (True, "sign_in", "needs_review", False),
            ):
                with self.subTest(binding=binding, enabled=enabled, action=action, verdict=verdict):
                    row = {"execution_id": "execution", "remote_session_id": "remote",
                           "manifest": {"environment": {"capture_failure_snapshot": enabled},
                           "cases": [{"plan": {"steps": [{"action": {"kind": action}}], "assertions": []}}]}}
                    rows = SimpleNamespace(find_one=AsyncMock(return_value=row),
                        update_one=AsyncMock(side_effect=[SimpleNamespace(matched_count=0), SimpleNamespace(matched_count=1)]))
                    reasons = {"step:0": "control_disabled"} if action == "click" else {}
                    report = GithubBrowserReport(checks={"step:0": verdict}, cleanup=True, step_reasons=reasons,
                                                 snapshot={"step": "step:0", "png": png})
                    slots = SimpleNamespace(delete_one=AsyncMock())
                    await hosted.finish({"approved_visual_execution_slots": slots}, rows,
                                        hosted.scope_for("PRJ", "execution"), "123", report, binding=binding)
                    outcome = rows.update_one.await_args.args[1]["$set"]["case_runs"][0]
                    self.assertEqual("automatic_snapshot" in outcome, expected)
                    if reasons:
                        self.assertIn("stayed disabled", outcome["step_reasons"]["step:0"])

    async def test_another_run_cannot_claim_or_read_credentials(self):
        rows = SimpleNamespace(find_one=AsyncMock(side_effect=[None, {"github_run_id": "123"}]))
        with patch("app.workers.project_execution_worker.private_payload", new_callable=AsyncMock) as credentials:
            with self.assertRaises(HTTPException) as error:
                await hosted.claim({}, rows, hosted.scope_for("PRJ", "execution"), "456")
            self.assertEqual(error.exception.status_code, 409)
            credentials.assert_not_awaited()

    async def test_claim_reclaims_and_reserves_the_selected_capacity_slot(self):
        from app.workers.approved_workflow_worker import SLOT

        case = {"testcase_id": "TC017"}
        for manifest_settings, binding, expected_slot in (
            ({}, "github_run_id", SLOT),
            ({"browserstack_connection": "own", "browserstack_account": "account"},
             "github_run_id", "project-browser-account:account"),
            ({}, "device_dispatch", "project-browser-device:123"),
        ):
            with self.subTest(slot=expected_slot):
                row = {"execution_id": "execution", binding: "123", "manifest": {"cases": [case], **manifest_settings},
                       "case_runs": [{}]}
                rows = SimpleNamespace(find_one=AsyncMock(side_effect=[None, row]),
                                       find_one_and_update=AsyncMock(return_value=row))
                slots = SimpleNamespace(delete_one=AsyncMock(), insert_one=AsyncMock(),
                                        update_one=AsyncMock(return_value=SimpleNamespace(matched_count=1)))
                with patch("app.workers.project_execution_worker.private_payload", new_callable=AsyncMock,
                           return_value={"plan": {}}):
                    result = await hosted.claim({"approved_visual_execution_slots": slots}, rows, {}, "123", binding=binding)

                self.assertEqual(result, {"plan": {}})
                expired = slots.delete_one.await_args.args[0]
                self.assertEqual(expired["_id"], expected_slot)
                self.assertIn("$lte", expired["expires_at"])
                self.assertEqual(slots.insert_one.await_args.args[0]["_id"], expected_slot)
                self.assertEqual(slots.update_one.await_args.args[0]["_id"], expected_slot)
                self.assertEqual(rows.find_one_and_update.await_args.args[1]["$set"]["lifecycle"], "running")

    async def test_report_cannot_pass_without_a_registered_browser(self):
        rows = SimpleNamespace(find_one=AsyncMock(return_value={
            "manifest": {"cases": [{"plan": {"steps": [{"action": {"kind": "open"}}], "assertions": []}}]}}),
            update_one=AsyncMock())
        report = SimpleNamespace(checks={"step:0": "passed"}, step_reasons={}, cleanup=True)
        with self.assertRaises(HTTPException) as error:
            await hosted.finish({}, rows, hosted.scope_for("PRJ", "execution"), "123", report)
        self.assertEqual(error.exception.status_code, 422)
        rows.update_one.assert_not_awaited()

    async def test_unknown_cleanup_cannot_pass_or_release_capacity(self):
        rows = SimpleNamespace(find_one=AsyncMock(return_value={
            "execution_id": "execution", "remote_session_id": "browser",
            "manifest": {"cases": [{"plan": {"steps": [{"action": {"kind": "open"}}], "assertions": []}}]}}),
            update_one=AsyncMock(side_effect=[SimpleNamespace(matched_count=0), SimpleNamespace(matched_count=1)]))
        slots = SimpleNamespace(delete_one=AsyncMock())
        report = SimpleNamespace(checks={"step:0": "passed"}, step_reasons={}, cleanup=False)
        await hosted.finish({"approved_visual_execution_slots": slots}, rows,
                            hosted.scope_for("PRJ", "execution"), "123", report)
        fields = rows.update_one.await_args.args[1]["$set"]
        self.assertEqual(fields["case_runs"][0]["verdict"], "needs_review")
        slots.delete_one.assert_not_awaited()
