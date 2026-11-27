"""Desktop dispatch plus real conversions with WARC2ZIP_BINARY when supplied."""

import csv
import io
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

import app as standalone
from conftest import make_wacz


def test_desktop_converts_multiple_files_next_to_input(warc_path, tmp_path, monkeypatch):
    folder = tmp_path / "spaces and ä"
    folder.mkdir()
    second = folder / "second.warc.gz"
    shutil.copy2(warc_path, second)
    elsewhere = tmp_path / "working"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    results = []
    assert standalone.convert_files([warc_path, second], lambda *event: results.append(event)) == 0
    assert len(list(warc_path.parent.glob("*.zip"))) == 1
    assert len(list(folder.glob("*.zip"))) == 1
    assert not list(elsewhere.glob("*.zip"))
    assert sum(kind == "success" for kind, _ in results) == 2


def test_desktop_continues_after_error(warc_path):
    results = []
    assert (
        standalone.convert_files(
            [warc_path.with_name("missing.warc.gz"), warc_path], lambda *event: results.append(event)
        )
        == 1
    )
    assert [kind for kind, _ in results if kind in ("error", "success")] == ["error", "success"]


def test_explicit_desktop_and_empty_launch(monkeypatch):
    calls = []
    monkeypatch.setattr(standalone, "desktop", lambda paths: calls.append(paths) or 0)
    monkeypatch.setattr(standalone, "explorer_launch", lambda: False)
    assert standalone.main(["--desktop", "a.warc.gz", "b.warc.gz"]) == 0
    assert standalone.main([]) == 0
    assert calls == [["a.warc.gz", "b.warc.gz"], []]


def test_cli_flags_are_forwarded(monkeypatch):
    monkeypatch.setattr(standalone, "explorer_launch", lambda: True)
    monkeypatch.setattr(sys, "argv", ["warc2zip"])
    monkeypatch.setattr(standalone.warc2zip, "cli", lambda: 7)
    assert standalone.main(["a.warc.gz", "--limit", "1"]) == 7
    assert sys.argv[1:] == ["a.warc.gz", "--limit", "1"]


@pytest.mark.skipif(sys.platform == "linux" and not os.environ.get("DISPLAY"), reason="Tk needs a display")
def test_desktop_window_converts_files(warc_path, tmp_path, monkeypatch):
    pytest.importorskip("tkinterdnd2")
    from tkinterdnd2 import TkinterDnD

    original_tk = TkinterDnD.Tk
    completed = []
    folder = tmp_path / "archives with {braces} ä"
    folder.mkdir()
    wacz_path = make_wacz(folder / "web capture.wacz", warc_path)
    sources = [str(warc_path), str(wacz_path)]

    def hidden_window():
        root = original_tk()
        root.withdraw()
        root.report_callback_exception = lambda *args: completed.append(args)
        delivered = False

        def deliver_drop():
            # Exercise the registered native callback through Tcl, including its DnD
            # argument substitution and a Tcl file list with spaces, braces and Unicode.
            zone = root.nametowidget(".dropzone")
            callback = root.tk.splitlist(zone.dnd_bind("<<Drop>>"))[0]
            assert root.tk.call("package", "present", "tkdnd")
            assert (
                root.tk.call(
                    callback,
                    "copy",
                    "copy",
                    "1",
                    "",
                    "",
                    "",
                    "",
                    tuple(sources),
                    "<<Drop>>",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    str(zone),
                    "0",
                    "0",
                )
                == "copy"
            )

        def check():
            nonlocal delivered
            text = str(root.nametowidget(".status").cget("text"))
            if text.startswith("Done") and not delivered:
                # Drop another batch while the same app is already running.
                deliver_drop()
                delivered = True
                root.after(100, check)
            elif text.startswith("Done") and len(list(folder.glob("*.zip"))) == 3:
                completed.append(text)
                root.destroy()
            elif text.startswith(("1 failed", "2 failed")):
                completed.append(text)
                root.destroy()
            else:
                root.after(100, check)

        root.after(100, check)
        root.after(30000, root.destroy)
        return root

    monkeypatch.setattr(TkinterDnD, "Tk", hidden_window)
    # A macOS windowed PyInstaller app has no stdin at all.
    monkeypatch.setattr(sys, "stdin", None)
    assert standalone.desktop([str(warc_path)]) == 0
    assert completed == ["Done. ZIP files saved next to your archives."]
    assert_zip(next(warc_path.parent.glob("*.zip")))
    assert len(list(folder.glob("*.zip"))) == 3


@pytest.fixture
def binary():
    value = os.environ.get("WARC2ZIP_BINARY")
    if not value:
        pytest.skip("Set WARC2ZIP_BINARY to test a frozen executable")
    path = Path(value).resolve()
    assert path.is_file(), path
    return path


def run_binary(binary, *args, cwd):
    result = subprocess.run([str(binary), *map(str, args)], cwd=cwd, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    return result


def assert_zip(path):
    with zipfile.ZipFile(path) as archive:
        assert archive.testzip() is None
        manifest = next(name for name in archive.namelist() if name.endswith("/manifest.csv"))
        rows = list(csv.DictReader(io.StringIO(archive.read(manifest).decode("utf-8"))))
        assert len(rows) == 3


def assert_outputs(output, source, wacz):
    if not wacz:
        assert_zip(output)
        return
    assert not output.exists()  # multiple WARC members create numbered outputs
    for index in range(2):
        assert_zip(output.with_stem(f"{output.stem}_{index:03d}"))
    with zipfile.ZipFile(source) as original, zipfile.ZipFile(output.with_stem(f"{output.stem}_wacz")) as saved:
        assert original.comment == saved.comment
        for name in ("pages/pages.jsonl", "datapackage.json", "indexes/index.cdx.gz"):
            assert original.read(name) == saved.read(name)


def archive_source(warc_path, tmp_path, wacz):
    source = tmp_path / ("archive with spaces ä.wacz" if wacz else "archive with spaces ä.warc.gz")
    if wacz:
        make_wacz(source, warc_path)
    else:
        shutil.copy2(warc_path, source)
    return source


@pytest.mark.parametrize("wacz", [False, True])
def test_binary_local_conversion(binary, warc_path, tmp_path, wacz):
    source = archive_source(warc_path, tmp_path, wacz)
    output = tmp_path / "result.zip"
    run_binary(binary, source, "--output", output, cwd=tmp_path)
    assert_outputs(output, source, wacz)
    result = run_binary(binary, "--help", cwd=tmp_path)
    assert "--metadata-only" in result.stdout


@pytest.mark.parametrize("wacz", [False, True])
def test_binary_http_conversion(binary, warc_path, ia_server, tmp_path, wacz):
    # HTTP input exercises frozen aiohttp/fsspec, not just warcio's local reader.
    source = archive_source(warc_path, tmp_path, wacz)
    suffix = "wacz" if wacz else "warc.gz"
    shutil.copy2(source, ia_server.directory / f"test.{suffix}")
    output = tmp_path / "http.zip"
    run_binary(binary, f"{ia_server.data_node}/items/test.{suffix}", "--output", output, cwd=tmp_path)
    assert_outputs(output, source, wacz)


@pytest.mark.parametrize("wacz", [False, True])
def test_binary_s3_conversion(binary, warc_path, ia_server, tmp_path, monkeypatch, wacz):
    source = archive_source(warc_path, tmp_path, wacz)
    ia_server.add("bucket", source)
    # A local path-style S3 endpoint exercises s3fs, aiobotocore and bundled service models.
    monkeypatch.setenv(
        "FSSPEC_S3",
        json.dumps(
            {
                "anon": True,
                "endpoint_url": f"{ia_server.data_node}/items",
                "client_kwargs": {"region_name": "us-east-1"},
            }
        ),
    )
    output = tmp_path / "s3.zip"
    run_binary(binary, f"s3://bucket/{source.name}", "--output", output, cwd=tmp_path)
    assert_outputs(output, source, wacz)


def test_binary_wacz_from_stdin(binary, warc_path, tmp_path):
    source = archive_source(warc_path, tmp_path, True)
    output = tmp_path / "stdin.zip"
    result = subprocess.run(
        [str(binary), "-", "--output", str(output)],
        cwd=tmp_path,
        input=source.read_bytes(),
        capture_output=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr.decode(errors="replace")
    assert_outputs(output, source, True)


def test_binary_routes_multiprocessing_helpers(binary, tmp_path):
    # PyInstaller's resource tracker must bypass CLI parsing and GUI startup.
    command = "from multiprocessing.resource_tracker import main; print('helper started')"
    result = run_binary(binary, "-B", "-S", "-I", "-c", command, cwd=tmp_path)
    assert result.stdout.strip() == "helper started"
    assert "unrecognized arguments" not in result.stderr
