"""Run approved cases on a manually started, paired Windows device."""
import argparse
import asyncio
from getpass import getpass
from pathlib import Path
import re
import sys

import httpx

from github_browserstack_worker import Worker, project_endpoint


class DeviceWorker(Worker):
    def __init__(self, args, token):
        root = project_endpoint(args.api, args.project)
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", args.environment):
            raise ValueError("Invalid environment ID")
        self.root = f"{root}/devices/{args.environment}"
        self.headers = {"Authorization": f"Bearer {token}"}
        self.chrome = str(args.chrome.resolve(strict=True))
        self.driver = str(args.driver.resolve(strict=True))

    async def request(self, client, operation, *, payload=None, get=False):
        return await client.request("GET" if get else "POST", f"{self.endpoint}/{operation}",
                                    headers=self.headers, json=payload)

    def configure_browser(self, payload):
        if payload["browser"] != "local":
            raise ValueError("Invalid browser for this device")
        payload.update(chrome=self.chrome, driver=self.driver)

    async def run(self):
        async with httpx.AsyncClient(timeout=8, follow_redirects=False) as client:
            while True:
                reply = await client.get(f"{self.root}/next", headers=self.headers)
                reply.raise_for_status()
                identity = reply.json()["execution_id"]
                if identity and re.fullmatch(r"[a-f0-9]{32}", identity):
                    self.endpoint = f"{self.root}/executions/{identity}"
                    reply = await self.request(client, "claim")
                    if reply.status_code not in (409, 425):
                        reply.raise_for_status()
                        await self.run_claimed(client, reply.json())
                await asyncio.sleep(3)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--environment", required=True)
    parser.add_argument("--chrome", type=Path, required=True)
    parser.add_argument("--driver", type=Path, required=True)
    options = parser.parse_args()
    try:
        if sys.platform != "win32":
            raise RuntimeError("The paired device worker requires Windows")
        worker = DeviceWorker(options, getpass("Device pairing token: "))
        print("Connecting paired device. Press Ctrl+C to stop.", flush=True)
        asyncio.run(worker.run())
    except KeyboardInterrupt:
        sys.exit(0)
    except Exception:
        sys.exit("Paired device stopped. Check its connection and Test Execution.")
