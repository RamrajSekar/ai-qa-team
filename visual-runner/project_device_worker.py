"""Run approved cases on an AIQA-paired Windows device."""
import argparse
import asyncio
from getpass import getpass
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

import httpx

from github_browserstack_worker import Worker


def device_endpoint(api, project, environment):
    api = api.rstrip("/")
    parsed = urlsplit(api)
    if (not parsed.hostname or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment or not re.fullmatch(r"[A-Za-z0-9._:/\[\]-]+", api)
            or parsed.scheme not in {"https", "http"} or "." in parsed.path.split("/") or ".." in parsed.path.split("/")
            or (parsed.scheme == "http" and parsed.hostname not in {"127.0.0.1", "::1", "localhost"})
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", project)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", environment)):
        raise ValueError("Invalid worker endpoint")
    return f"{api}/projects/{project}/test-results/devices/{environment}"


class DeviceWorker(Worker):
    def __init__(self, args, token):
        self.root = device_endpoint(args.api, args.project, args.environment)
        self.headers = {"Authorization": f"Bearer {token}"}
        self.chrome = str(args.chrome.resolve(strict=True))
        self.driver = str(args.driver.resolve(strict=True))
        self.installed_chrome = getattr(args, "installed_chrome", False)

    async def request(self, client, operation, *, payload=None, get=False):
        return await client.request("GET" if get else "POST", f"{self.endpoint}/{operation}",
                                    headers=self.headers, json=payload)

    def configure_browser(self, payload):
        if payload["browser"] != "local":
            raise ValueError("Invalid browser for this device")
        payload.update(chrome=self.chrome, driver=self.driver, installed_chrome=self.installed_chrome)

    async def run(self, *, check_only=False):
        async with httpx.AsyncClient(timeout=8, follow_redirects=False, trust_env=False) as client:
            delay = 3
            announced = False
            while True:
                try:
                    reply = await client.get(f"{self.root}/next", headers=self.headers)
                    if reply.status_code == 429 or reply.status_code >= 500:
                        reply.raise_for_status()
                except (httpx.TransportError, httpx.HTTPStatusError):
                    if check_only:
                        raise
                    await asyncio.sleep(delay)
                    delay = min(delay * 2, 60)
                    continue
                reply.raise_for_status()
                identity = reply.json()["execution_id"]
                if check_only:
                    print("AIQA Worker connected. No test was claimed.", flush=True)
                    return
                if not announced:
                    print("AIQA Worker online. Start a test from the AIQA portal.", flush=True)
                    announced = True
                delay = 3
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
    parser.add_argument("--installed-chrome", action="store_true")
    parser.add_argument("--token-stdin", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--check", action="store_true", help="Verify pairing without claiming a test.")
    options = parser.parse_args()
    try:
        if sys.platform != "win32":
            raise RuntimeError("The paired device worker requires Windows")
        token = sys.stdin.readline(128).strip() if options.token_stdin else getpass("Device pairing token: ")
        if not re.fullmatch(r"[a-f0-9]{32}\.[A-Za-z0-9_-]{43}", token):
            raise ValueError("Invalid device token")
        worker = DeviceWorker(options, token)
        asyncio.run(worker.run(check_only=options.check))
    except KeyboardInterrupt:
        sys.exit(0)
    except Exception:
        sys.exit("Paired device stopped. Check its connection and Test Execution.")
