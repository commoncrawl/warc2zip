"""Keep build artifacts limited to executables and the required macOS app bundle."""

import tarfile

import pytest

from package import package


@pytest.mark.parametrize("target", ["windows-x64", "windows-arm64", "linux-x64", "linux-arm64", "macos-x64", "macos-arm64"])
def test_artifacts_contain_only_executables(target, tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    executable = "warc2zip.exe" if target.startswith("windows-") else "warc2zip"
    source = dist / executable
    source.write_bytes(b"executable contents")
    source.chmod(0o755)
    for name in ("README.md", "LICENSE", "screenshot.png", "warc2zip.desktop"):
        (dist / name).write_text("exclude this sidecar")
    expected = {executable}
    if target.startswith("macos-"):
        app = dist / "warc2zip.app" / "Contents" / "MacOS"
        app.mkdir(parents=True)
        (app / "warc2zip-desktop").write_bytes(b"desktop executable")
        (app / "warc2zip-desktop").chmod(0o755)
        expected.add("warc2zip.app.tar.gz")
    output = package(target, dist)
    assert {p.name for p in output.iterdir()} == expected
    assert (output / executable).read_bytes() == source.read_bytes()
    if target.startswith("macos-"):
        with tarfile.open(output / "warc2zip.app.tar.gz") as archive:
            assert all(m.name == "warc2zip.app" or m.name.startswith("warc2zip.app/") for m in archive.getmembers())
            member = archive.getmember("warc2zip.app/Contents/MacOS/warc2zip-desktop")
            assert member.mode == (app / "warc2zip-desktop").stat().st_mode & 0o777
            assert archive.extractfile(member).read() == b"desktop executable"
