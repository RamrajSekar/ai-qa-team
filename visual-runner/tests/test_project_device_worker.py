import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from project_device_worker import DeviceWorker, device_endpoint
from lab.webdriver import browser_version_matches


class DeviceWorkerTests(unittest.IsolatedAsyncioTestCase):
    def test_installed_chrome_can_differ_in_patch_only(self):
        for version, expected in (("159.0.8154.113", True), ("159.0.8155.59", False), ("159.0.8154", False)):
            self.assertEqual(browser_version_matches(version, "159.0.8154.59", installed_chrome=True), expected)
        self.assertFalse(browser_version_matches("159.0.8154.113", "159.0.8154.59"))

    def test_production_preview_and_loopback_have_separate_api_roots(self):
        suffix = "/projects/P1/test-results/devices/E1"
        for url in ("https://ai-qa-team-api.vercel.app", "https://preview.example.test/api",
                    "http://127.0.0.1:8000", "http://[::1]:8000"):
            self.assertEqual(device_endpoint(url, "P1", "E1"), url + suffix)
        for url in ("http://preview.example.test", "https://user@preview.example.test",
                    "https://preview.example.test/api/../other", "https://preview.example.test/?token=example"):
            with self.assertRaises(ValueError):
                device_endpoint(url, "P1", "E1")

    def worker(self):
        fixture = Path(__file__)
        args = SimpleNamespace(api="https://api.example.test", project="P1", environment="E1",
                               chrome=fixture, driver=fixture)
        return DeviceWorker(args, "a" * 32 + "." + "b" * 43)

    async def test_check_sends_heartbeat_without_claiming_queued_execution(self):
        worker = self.worker()
        request = AsyncMock(return_value=httpx.Response(200, json={"execution_id": "c" * 32},
                                                         request=httpx.Request("GET", worker.root + "/next")))
        client = SimpleNamespace(get=request)
        async_client = AsyncMock()
        async_client.__aenter__.return_value = client
        with patch("project_device_worker.httpx.AsyncClient", return_value=async_client), patch("builtins.print"):
            await worker.run(check_only=True)
        request.assert_awaited_once_with(worker.root + "/next", headers=worker.headers)
        self.assertFalse(hasattr(worker, "endpoint"))

    async def test_offline_poll_reconnects_and_runs_a_claim_once(self):
        worker = self.worker()
        identity = "c" * 32
        request = httpx.Request("GET", worker.root + "/next")
        client = SimpleNamespace(get=AsyncMock(side_effect=[
            httpx.ConnectError("offline"), httpx.Response(200, json={"execution_id": identity}, request=request),
            asyncio.CancelledError(),
        ]))
        async_client = AsyncMock()
        async_client.__aenter__.return_value = client
        report = {"browser": "local"}
        with (patch("project_device_worker.httpx.AsyncClient", return_value=async_client),
              patch("project_device_worker.asyncio.sleep", new_callable=AsyncMock) as delay,
              patch.object(worker, "request", new=AsyncMock(return_value=httpx.Response(200, json=report, request=request))) as claim,
              patch.object(worker, "run_claimed", new_callable=AsyncMock) as run_claimed,
              patch("builtins.print")):
            with self.assertRaises(asyncio.CancelledError):
                await worker.run()
        self.assertEqual(worker.endpoint, f"{worker.root}/executions/{identity}")
        claim.assert_awaited_once_with(client, "claim")
        run_claimed.assert_awaited_once_with(client, report)
        self.assertEqual([call.args for call in delay.await_args_list], [(3,), (3,)])
