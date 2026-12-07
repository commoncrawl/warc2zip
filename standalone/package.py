"""Prepare executable-only artifacts, preserving macOS app symlinks in a tarball."""

import argparse
import shutil
import tarfile
from pathlib import Path


TARGETS = tuple(f"{system}-{arch}" for system in ("windows", "macos", "linux") for arch in ("x64", "arm64"))


def package(target, dist=Path("dist")):
    output = dist / target
    output.mkdir(parents=True, exist_ok=True)
    executable = "warc2zip.exe" if target.startswith("windows-") else "warc2zip"
    shutil.copy2(dist / executable, output / executable)
    if target.startswith("macos-"):
        # A macOS app is a directory bundle. Tar preserves its executable modes,
        # framework symlinks, and required resources when downloaded on any OS.
        with tarfile.open(output / "warc2zip.app.tar.gz", "w:gz") as archive:
            archive.add(dist / "warc2zip.app", arcname="warc2zip.app")
    return output


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("target", choices=TARGETS)
    args = parser.parse_args()
    print(package(args.target))


if __name__ == "__main__":
    main()
