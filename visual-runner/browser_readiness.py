"""Standalone blank-page launch and cleanup check. Takes no target URL or app credentials."""
import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from lab.webdriver import DirectWebDriver
from workflow_preflight import BrowserStackAdapter, execute


class LocalChromeReadiness:
    def __init__(self, chrome, driver, workspace):
        self.chrome, self.driver, self.workspace = chrome, driver, workspace
        self.browser = None
        self.cleanup_confirmed = False

    def record_cleanup(self, status):
        if status.get("cleanup") == "driver_exited_job_closed":
            self.cleanup_confirmed = True

    def open(self):
        self.browser = DirectWebDriver(
            str(self.chrome), str(self.driver), "http://127.0.0.1:1", False,
            self.workspace, lambda: None, telemetry=self.record_cleanup,
        )

    def verify_blank(self):
        self.browser.command("POST", "url", {"url": "about:blank"})
        if self.browser.command("GET", "url") != "about:blank":
            raise RuntimeError("PREFLIGHT_ORIGIN_REJECTED")

    def close(self):
        if self.browser:
            self.browser.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    targets = parser.add_subparsers(dest="target", required=True)
    local = targets.add_parser("local")
    local.add_argument("--chrome", type=Path, required=True)
    local.add_argument("--driver", type=Path, required=True)
    targets.add_parser("browserstack")
    args = parser.parse_args()

    if args.target == "local":
        if os.name != "nt" or not args.chrome.is_file() or not args.driver.is_file():
            parser.error("Local readiness requires Windows and paths to matching Chrome and ChromeDriver binaries.")
        workspace = TemporaryDirectory(prefix="aiqa-browser-readiness-")
        adapter = LocalChromeReadiness(args.chrome.resolve(), args.driver.resolve(), Path(workspace.name))
        try:
            ready = execute(adapter)
        finally:
            # Windows can briefly retain profile handles after the browser exits.
            deadline = time.monotonic() + 5
            while True:
                try:
                    workspace.cleanup()
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        adapter.cleanup_confirmed = False
                        break
                    time.sleep(0.2)
    else:
        credentials = {"username": os.getenv("BROWSERSTACK_USERNAME"), "access_key": os.getenv("BROWSERSTACK_ACCESS_KEY")}
        if not all(credentials.values()):
            parser.error("BrowserStack provider credentials are missing from the environment.")
        adapter = BrowserStackAdapter(credentials, lambda _: None)
        ready = execute(adapter)

    print(json.dumps({"target": args.target, "browser_ready": ready, "cleanup_confirmed": adapter.cleanup_confirmed}))
    return 0 if ready and adapter.cleanup_confirmed else 1


if __name__ == "__main__":
    raise SystemExit(main())
