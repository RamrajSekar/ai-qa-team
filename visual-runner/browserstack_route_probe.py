"""Credential-free route qualification on a dedicated Windows test worker."""
import os
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread

from browserstack_tunnel import BrowserStackTunnel
from orangehrm_pilot import HOST, LOGIN, OrangeHRMProxy, PilotProxy, element, until
from project_browser import ProjectHostedChrome


BLOCKED_HOST = "example.com"


def probe_worker_environment(binary, credentials):
    payload = {"operation": "project-browser-v1", "host": HOST, "url": LOGIN, "browser": "browserstack",
               "provider": {**credentials, "tunnel_binary": binary}, "plan": {
                   "steps": [{"action": {"kind": "open"}, "check": {"kind": "login_form"}}], "assertions": []}}
    baseline = {"SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE"}
    windows_runtime = {"PATH", "COMSPEC", "PROGRAMDATA", "ALLUSERSPROFILE", "HOMEDRIVE", "HOMEPATH",
                       "PROGRAMFILES", "PROGRAMFILES(X86)"}
    windows_runtime.update({"COMMONPROGRAMFILES", "COMMONPROGRAMFILES(X86)", "COMMONPROGRAMW6432",
                            "PROGRAMW6432", "OS", "PROCESSOR_ARCHITECTURE", "PROCESSOR_IDENTIFIER",
                            "PROCESSOR_LEVEL", "PROCESSOR_REVISION", "NUMBER_OF_PROCESSORS", "PUBLIC",
                            "PATHEXT", "SESSIONNAME", "USERNAME", "USERDOMAIN", "COMPUTERNAME", "CI", "GITHUB_ACTIONS"})
    for label, allowed in (("Windows runtime", baseline | windows_runtime),):
        result = subprocess.run([sys.executable, "-E", "-s", str(Path(__file__).with_name("project_browser.py"))],
                                input=json.dumps(payload) + "\n", encoding="utf-8", stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=100,
                                env={key: value for key, value in os.environ.items() if key.upper() in allowed})
        records = [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
        report = next((event for event in records if event.get("event") == "result"), {})
        stage = report.get("diagnostic")
        if stage not in ("tunnel_start", "browser_session", "browser_steps"):
            stage = "none"
        passed = report.get("checks", {}).get("step:0") == "passed"
        print(f"Worker environment {label}: login form passed={passed}, startup stage={stage}, "
              f"cleanup confirmed={report.get('cleanup') is True}.", flush=True)


class QualificationProxy(OrangeHRMProxy):
    def handle(self):
        # Observe only the fixed negative control. The guard still processes the request.
        if self.rfile.peek(2048).split()[:2] == [b"CONNECT", f"{BLOCKED_HOST}:443".encode()]:
            self.server.blocked_host_requested.set()
        super().handle()


def qualify(binary, credentials):
    with PilotProxy(("127.0.0.1", 0), QualificationProxy) as proxy, TemporaryDirectory() as workspace:
        proxy.allowed_host = HOST
        proxy.blocked_host_requested = Event()
        Thread(target=proxy.serve_forever, daemon=True).start()
        try:
            with BrowserStackTunnel(binary, credentials["access_key"], proxy.server_address[1], Path(workspace)) as identity:
                print("Restricted tunnel connected.", flush=True)
                browser = ProjectHostedChrome(credentials, identity, proxy)
                browser.on_session = lambda _: None
                try:
                    browser.open()
                    browser.command("POST", "url", {"url": LOGIN})
                    approved = browser.command("GET", "url") == LOGIN and bool(
                        until(lambda: element(browser, "form input[type='password']"), seconds=10)
                    )
                    print(f"Approved login form rendered: {approved}.", flush=True)
                    try:
                        browser.command("POST", "url", {"url": f"https://{BLOCKED_HOST}/"})
                        denied = browser.command("GET", "title") != "Example Domain"
                    except RuntimeError:
                        denied = True
                    blocked = denied and proxy.blocked_host_requested.is_set()
                    print(f"Different public hostname blocked by the guard: {blocked}.", flush=True)
                finally:
                    browser.close()
                    print(f"Cloud browser cleanup confirmed: {browser.cleanup_confirmed}.", flush=True)
            print("Worker tunnel closed.", flush=True)
            return approved and blocked and browser.cleanup_confirmed
        finally:
            proxy.shutdown()


def main():
    if len(sys.argv) != 2:
        raise SystemExit("Provide the path to the signed BrowserStack Local binary.")
    credentials = {"username": os.getenv("BROWSERSTACK_USERNAME"), "access_key": os.getenv("BROWSERSTACK_ACCESS_KEY")}
    if not all(credentials.values()):
        raise SystemExit("BrowserStack probe credentials are missing.")
    try:
        probe_worker_environment(sys.argv[1], credentials)
        if qualify(sys.argv[1], credentials):
            return
    except Exception:
        pass  # Provider diagnostics can contain sensitive details.
    raise SystemExit("BrowserStack route qualification did not pass.")


if __name__ == "__main__":
    main()
