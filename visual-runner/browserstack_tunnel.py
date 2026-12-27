"""Bounded BrowserStack Local tunnel to the worker's per-run HTTPS guard."""
import json
import os
from pathlib import Path
import ssl
import subprocess
from uuid import uuid4

from lab.runtime import WindowsProcessTree


class BrowserStackTunnel:
    def __init__(self, binary, access_key, proxy_port, workspace):
        self.identity = "aiqa-" + uuid4().hex
        self.binary = Path(binary)
        self.workspace = workspace
        self.proxy_port = proxy_port
        self.access_key = access_key
        self.tree = None

    def __enter__(self):
        if not self.binary.is_absolute() or not self.binary.is_file():
            raise RuntimeError("BrowserStack Local binary is unavailable")
        self.tree = WindowsProcessTree()
        try:
            ca_file = self.workspace / "windows-trusted-roots.pem"
            # The binary has its own trust store. Use the Windows roots already trusted for TLS.
            roots = [ssl.DER_cert_to_PEM_cert(cert) for cert, encoding, trust in ssl.enum_certificates("ROOT")
                     if encoding == "x509_asn" and (trust is True or "1.3.6.1.5.5.7.3.1" in trust)]
            if not roots:
                raise RuntimeError("Windows TLS roots are unavailable")
            ca_file.write_text("".join(roots), encoding="ascii")
            # Keep the provider key out of logs, the command line, and the browser capabilities.
            config = self.workspace / "tunnel.yml"
            fd = os.open(config, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump({"key": self.access_key}, handle)
                process = self.tree.launch(
                    [str(self.binary), "--config-file", str(config), "--daemon", "start",
                     "--local-identifier", self.identity, "--force-local", "--force-proxy",
                     "--local-proxy-host", "127.0.0.1", "--local-proxy-port", str(self.proxy_port),
                     "--only-automate", "--disable-dashboard", "--disable-proxy-discovery",
                     "--use-ca-certificate", str(ca_file),
                     "--log-file", str(self.workspace / "local.log")],
                    cwd=self.workspace, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                )
                server_output, error_output = process.communicate(timeout=32)
                status = json.loads(server_output or error_output)
                if process.returncode or status.get("state") != "connected":
                    raise RuntimeError("BrowserStack restricted tunnel did not connect")
            finally:
                config.unlink(missing_ok=True)
        except BaseException:
            self.tree.close()
            raise RuntimeError("BrowserStack restricted tunnel did not connect") from None
        return self.identity

    def __exit__(self, *_):
        self.tree.close()
