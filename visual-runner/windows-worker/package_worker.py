"""Build the standalone Windows worker ZIP from vetted runtime and browser inputs."""
import argparse
from hashlib import file_digest
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile


TOOLS = Path(__file__).resolve().parent
RUNNER = TOOLS.parent
RUNNER_FILES = (
    "project_device_worker.py", "project_browser.py", "project_dropdown.py", "project_table.py",
    "github_browserstack_worker.py", "browserstack_tunnel.py", "workflow_preflight.py", "orangehrm_pilot.py",
    "lab/__init__.py", "lab/runtime.py", "lab/webdriver.py",
)
PACKAGES = {"anyio", "certifi", "h11", "httpcore", "httpx", "idna", "robot", "robotframework",
            "sniffio", "typing_extensions"}
INSTALLER_FILES = (
    "Install-AIQAWorker.ps1", "Start-AIQAWorker.ps1", "WorkerEndpoint.ps1", "WorkerBrowser.ps1",
    "WorkerManager.ps1", "WorkerSetupDialog.ps1", "chrome-for-testing.json",
)
SUPPORT = "Setup files/"


def add_tree(archive, root, prefix):
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if path.is_file() and "__pycache__" not in relative.parts and path.suffix != ".pyc":
            archive.write(path, f"{prefix}/{relative.as_posix()}")


def package(options):
    runtime = options.python.resolve()
    browser = options.browser.resolve() if options.browser else None
    chrome = json.loads((TOOLS / "chrome-for-testing.json").read_text(encoding="utf-8"))
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", options.build):
        raise ValueError("Use a valid build name")
    required_files = [runtime / "python.exe", runtime / "python312.zip"]
    if browser:
        required_files.extend(browser / name for name in
            ("chrome-win64/chrome.exe", "chrome-win64/setup.exe", "chromedriver-win64/chromedriver.exe"))
    for required in required_files:
        if not required.is_file():
            raise ValueError(f"Required package file is missing: {required.name}")
    output = options.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temporary:
        staged = Path(temporary) / output.name
        with ZipFile(staged, "w", compression=ZIP_DEFLATED, compresslevel=3) as archive:
            launcher = "Install AIQA Worker.cmd"
            archive.write(TOOLS / launcher, launcher)
            for name in INSTALLER_FILES:
                archive.write(TOOLS / name, SUPPORT + name)
            archive.writestr(SUPPORT + "worker-build.json", json.dumps({"build": options.build, "chrome_version": chrome["version"]}))
            archive.writestr(SUPPORT + "python/python312._pth", "python312.zip\n.\nLib\\site-packages\n..\\worker\n")
            for path in sorted(runtime.iterdir()):
                if path.is_file() and (path.suffix in {".dll", ".pyd", ".cat"} or path.name in {"python.exe", "python312.zip", "LICENSE.txt"}):
                    archive.write(path, f"{SUPPORT}python/{path.name}")
            dependencies = runtime / "Lib/site-packages"
            installed = {path.name for path in dependencies.iterdir()}
            if not {"httpx", "robot", "typing_extensions.py"} <= installed:
                raise ValueError("Install the pinned visual-runner requirements into the bundled Python")
            for path in sorted(dependencies.iterdir()):
                family = path.name.split("-", 1)[0] if path.name.endswith(".dist-info") else path.stem
                if family in PACKAGES:
                    prefix = f"{SUPPORT}python/Lib/site-packages/{path.name}"
                    if path.is_dir():
                        add_tree(archive, path, prefix)
                    else:
                        archive.write(path, prefix)
            for name in RUNNER_FILES:
                archive.write(RUNNER / name, f"{SUPPORT}worker/{name}")
            if browser:
                for name in ("chrome-win64", "chromedriver-win64"):
                    add_tree(archive, browser / name, f"{SUPPORT}browser/{name}")
        staged.replace(output)
    with output.open("rb") as bundle:
        digest = file_digest(bundle, "sha256").hexdigest()
    output.with_suffix(".sha256").write_text(f"{digest}  {output.name}\n", encoding="ascii")
    print(f"Packaged AIQA Worker for Windows: {output.name}")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--python", type=Path, required=True)
    cli.add_argument("--browser", type=Path, help="Include a pre-provisioned browser in an offline build.")
    cli.add_argument("--build", required=True)
    cli.add_argument("--output", type=Path, required=True)
    package(cli.parse_args())
