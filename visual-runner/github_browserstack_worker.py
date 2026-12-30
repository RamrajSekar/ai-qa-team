"""Run the one case assigned to this GitHub Actions job."""
import asyncio
import json
import os
from pathlib import Path
import re
import sys
from time import monotonic
from urllib.parse import urlsplit

import httpx

MAX_AUTOMATIC_BASE64 = 32_768


class WorkerStartupError(RuntimeError):
    def __init__(self, stage, response, error):
        status = response.status_code if response is not None else "unavailable"
        super().__init__(f"{stage} failed (HTTP status: {status}; {type(error).__name__}).")


def project_endpoint(api, project):
    api = api.rstrip("/")
    base = urlsplit(api)
    if (base.scheme != "https" or not base.hostname or base.username or base.query or base.fragment
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", project)):
        raise ValueError("Invalid worker configuration")
    return f"{api}/projects/{project}/test-results"


class Worker:
    def __init__(self):
        root = project_endpoint(os.environ["AIQA_API_URL"], os.environ["AIQA_PROJECT"])
        execution = os.environ["AIQA_EXECUTION"]
        if not re.fullmatch(r"[a-f0-9]{32}", execution):
            raise ValueError("Invalid worker configuration")
        self.endpoint = f"{root}/executions/{execution}/github"
        self.token = ""
        self.refresh_at = 0

    async def request(self, client, operation, *, payload=None, get=False):
        if monotonic() >= self.refresh_at:
            reply = None
            try:
                identity_url = httpx.URL(os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"]).copy_merge_params(
                    {"audience": "aiqa-browserstack-worker"})
                reply = await client.get(identity_url,
                    headers={"Authorization": "Bearer " + os.environ["ACTIONS_ID_TOKEN_REQUEST_TOKEN"]})
                reply.raise_for_status()
                token = reply.json()["value"]
                if not isinstance(token, str) or not token:
                    raise ValueError("Identity response is missing a token")
            except Exception as error:
                raise WorkerStartupError("GitHub identity token request", reply, error) from None
            self.token = token
            self.refresh_at = monotonic() + 120
            print(f"GitHub identity token received (HTTP {reply.status_code}).", flush=True)
        return await client.request("GET" if get else "POST", f"{self.endpoint}/{operation}",
            headers={"Authorization": "Bearer " + self.token}, json=payload)

    async def claim(self, client):
        reply = None
        claim_pending = False
        try:
            async with asyncio.timeout(150):
                while True:
                    reply = None
                    reply = await self.request(client, "claim")
                    if reply.status_code != 425:
                        reply.raise_for_status()
                        payload = reply.json()
                        if not isinstance(payload, dict):
                            raise ValueError("Claim response must be an object")
                        print(f"AIQA claim accepted (HTTP {reply.status_code}).", flush=True)
                        return payload
                    if not claim_pending:
                        print("AIQA claim is waiting for dispatch registration (HTTP 425).", flush=True)
                        claim_pending = True
                    await asyncio.sleep(3)
        except WorkerStartupError:
            raise
        except Exception as error:
            raise WorkerStartupError("AIQA claim", reply, error) from None

    def configure_browser(self, payload):
        provider = payload.get("provider") or {"username": os.environ["BROWSERSTACK_USERNAME"],
                                              "access_key": os.environ["BROWSERSTACK_ACCESS_KEY"]}
        payload["provider"] = {**provider, "tunnel_binary": os.environ["AIQA_BROWSERSTACK_BINARY"]}

    async def execute(self, client, payload):
        active = await self.request(client, "active", get=True)
        if active.status_code == 409:
            return {"checks": {}, "step_reasons": {}, "cleanup": True}
        active.raise_for_status()
        self.configure_browser(payload)
        capture = payload.get("capture_failure_snapshot") is True
        env = {key: value for key, value in os.environ.items() if key.upper() in {
            "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE",
        }}
        browser = await asyncio.create_subprocess_exec(sys.executable, "-E", "-s", str(Path(__file__).with_name("project_browser.py")),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, env=env,
            limit=8192 + MAX_AUTOMATIC_BASE64 if capture else 8192)
        pending = None
        try:
            browser.stdin.write((json.dumps(payload) + "\n").encode())
            payload.clear()
            await browser.stdin.drain()
            browser.stdin.close()
            pending = asyncio.create_task(browser.stdout.readline())
            while True:
                (await self.request(client, "active", get=True)).raise_for_status()
                done, _ = await asyncio.wait({pending}, timeout=2)
                if not done:
                    continue
                event = json.loads(pending.result())
                if event["event"] == "session":
                    (await self.request(client, "session", payload={"session_id": event["id"]})).raise_for_status()
                    pending = asyncio.create_task(browser.stdout.readline())
                    continue
                if event["event"] != "result" or await browser.wait():
                    raise RuntimeError("Browser output was not confirmed")
                diagnostic = event.get("diagnostic")
                if diagnostic in ("tunnel_start", "browser_session", "browser_steps"):
                    print(f"BrowserStack did not complete stage: {diagnostic}.", flush=True)
                result = {key: event[key] for key in ("checks", "step_reasons", "cleanup")}
                snapshot = event.get("snapshot")
                if (capture and isinstance(snapshot, dict) and isinstance(snapshot.get("step"), str)
                        and re.fullmatch(r"step:[0-9]{1,2}", snapshot["step"])):
                    png = snapshot.get("png")
                    if isinstance(png, str) and 0 < len(png) <= MAX_AUTOMATIC_BASE64:
                        result["snapshot"] = {"step": snapshot["step"], "png": png}
                return result
        finally:
            if pending is not None:
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
            if browser.returncode is None:
                browser.kill()
                await browser.wait()

    async def run(self):
        async with httpx.AsyncClient(timeout=8, follow_redirects=False) as client:
            payload = await self.claim(client)
            await self.run_claimed(client, payload)

    async def run_claimed(self, client, payload):
        try:
            async with asyncio.timeout(90):
                report = await self.execute(client, payload)
        except Exception:
            report = {"checks": {}, "step_reasons": {}, "cleanup": False}
        (await self.request(client, "finish", payload=report)).raise_for_status()
        if not report["cleanup"]:
            raise RuntimeError("Browser cleanup was not confirmed")


if __name__ == "__main__":
    try:
        asyncio.run(Worker().run())
    except WorkerStartupError as error:
        sys.exit(str(error))
    except Exception:
        sys.exit("Hosted BrowserStack execution stopped. See Test Execution for status.")
