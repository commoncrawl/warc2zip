"""Build, smoke-test and package for the OS and architecture running this script."""

import os
import platform
import subprocess
import sys
from pathlib import Path


def main():
    directory = Path(__file__).resolve().parent
    system = {"Windows": "windows", "Darwin": "macos", "Linux": "linux"}[platform.system()]
    # platform.machine() can describe the host rather than the Python process on Windows ARM.
    machine = (
        os.environ.get("PROCESSOR_ARCHITECTURE", platform.machine()) if system == "windows" else platform.machine()
    )
    architecture = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}[machine.lower()]
    target = f"{system}-{architecture}"
    executable = directory / "dist" / ("warc2zip.exe" if system == "windows" else "warc2zip")
    subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--clean", "--noconfirm", "warc2zip.spec"], cwd=directory, check=True
    )
    subprocess.run(
        [sys.executable, "-m", "pytest", "-q"],
        cwd=directory,
        check=True,
        env={**os.environ, "WARC2ZIP_BINARY": str(executable)},
    )
    subprocess.run([sys.executable, "package.py", target], cwd=directory, check=True)


if __name__ == "__main__":
    main()
