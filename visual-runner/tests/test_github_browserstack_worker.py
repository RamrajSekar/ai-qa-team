from contextlib import redirect_stdout
from io import StringIO
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import httpx

from github_browserstack_worker import Worker, WorkerStartupError


class WorkerStartupTest(IsolatedAsyncioTestCase):
    async def claim(self, identity_status=200, claim_status=200, disconnect=False):
        def respond(request):
            if request.url.host == "identity.example":
                return httpx.Response(identity_status, json={"value": "private-github-token"})
            if disconnect:
                raise httpx.ConnectError("private transport details", request=request)
            return httpx.Response(claim_status, json={"credential": "private-claim-content"})

        with patch.dict("os.environ", {
            "AIQA_API_URL": "https://aiqa.example/api",
            "AIQA_PROJECT": "PRJ026",
            "AIQA_EXECUTION": "e" * 32,
            "ACTIONS_ID_TOKEN_REQUEST_URL": "https://identity.example/token",
            "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "private-request-token",
        }):
            async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
                return await Worker().claim(client)

    async def test_separates_identity_errors_from_claim_errors_without_leaking_response(self):
        for identity_status, claim_status, disconnect, expected in (
            (403, 200, False, "GitHub identity token request failed (HTTP status: 403; HTTPStatusError)."),
            (200, 401, False, "AIQA claim failed (HTTP status: 401; HTTPStatusError)."),
            (200, 200, True, "AIQA claim failed (HTTP status: unavailable; ConnectError)."),
        ):
            with self.subTest(expected=expected), redirect_stdout(StringIO()) as output:
                with self.assertRaises(WorkerStartupError) as error:
                    await self.claim(identity_status, claim_status, disconnect)
                self.assertEqual(str(error.exception), expected)
                self.assertNotIn("private", output.getvalue())

    async def test_reports_successful_handoff_without_logging_payload(self):
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(await self.claim(), {"credential": "private-claim-content"})
        self.assertEqual(output.getvalue().splitlines(), [
            "GitHub identity token received (HTTP 200).", "AIQA claim accepted (HTTP 200).",
        ])
