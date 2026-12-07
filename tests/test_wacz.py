"""WACZ dispatch, lossless ancillary files, sources and existing conversion options."""

import csv
import gzip
import io
import sys
import zipfile
from types import SimpleNamespace

import pytest

from warc2zip import main


def make_wacz(path, warc_path, count=2):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.comment = b"container comment"
        for index in range(count):
            # Include compressed and uncompressed WARCs, both nested in the container.
            name = f"archive/{index}/test.warc" + (".gz" if index else "")
            data = warc_path.read_bytes()
            archive.writestr(name, data if index else gzip.decompress(data))
        archive.writestr("pages/", b"")
        archive.writestr("pages/pages.jsonl", b'{"url":"https://example.com/"}\n')
        archive.writestr("datapackage.json", b'{"profile":"data-package"}')
        archive.writestr("indexes/index.cdx.gz", b"\x00\xff\x01\x80")
        archive.writestr("../kept-as-a-zip-entry.txt", b"do not extract")
    return path


def manifest(path):
    with zipfile.ZipFile(path) as archive:
        name = next(n for n in archive.namelist() if n.endswith("/manifest.csv"))
        return list(csv.DictReader(io.StringIO(archive.read(name).decode())))


@pytest.mark.parametrize("count", [0, 1, 2])
def test_output_names_and_ancillary_contents(warc_path, tmp_path, count):
    source = make_wacz(tmp_path / "input.wacz", warc_path, count)
    output = tmp_path / "result.custom.zip"
    assert main(str(source), str(output)) == 0
    expected = {"result.custom_wacz.zip"}
    if count == 1:
        expected.add(output.name)
    elif count > 1:
        expected.update(f"result.custom_{i:03d}.zip" for i in range(count))
    assert {p.name for p in tmp_path.glob("*.zip")} == expected
    with zipfile.ZipFile(source) as original, zipfile.ZipFile(tmp_path / "result.custom_wacz.zip") as saved:
        assert saved.comment == original.comment
        others = [m for m in original.infolist() if not m.filename.endswith((".warc", ".warc.gz"))]
        assert saved.namelist() == [m.filename for m in others]
        for member, copied in zip(others, saved.infolist()):
            assert saved.read(copied) == original.read(member)
            assert copied.date_time == member.date_time
            assert copied.external_attr == member.external_attr
    assert not (tmp_path.parent / "kept-as-a-zip-entry.txt").exists()


@pytest.mark.parametrize("output_format", ["flat", "sidecar"])
@pytest.mark.parametrize("metadata_only", [False, True])
def test_options_and_member_provenance(warc_path, tmp_path, output_format, metadata_only):
    source = make_wacz(tmp_path / "input.wacz", warc_path)
    assert main(str(source), str(tmp_path / "out.zip"), limit=1,
                output_format=output_format, metadata_only=metadata_only) == 0
    for index in range(2):
        output = tmp_path / f"out_{index:03d}.zip"
        rows = manifest(output)
        assert len(rows) == 1
        name = f"archive/{index}/test.warc" + (".gz" if index else "")
        assert rows[0]["source_uri"] == f"zip://{name}::{source}"
        with zipfile.ZipFile(output) as archive:
            payloads = [n for n in archive.namelist() if n.endswith("1000000.html")]
            assert bool(payloads) is not metadata_only
            assert any(n.endswith(".response.http") for n in archive.namelist()) == (output_format == "sidecar")


def test_dry_run_creates_no_outputs(warc_path, tmp_path, capsys):
    source = make_wacz(tmp_path / "input.wacz", warc_path)
    main(str(source), str(tmp_path / "out.zip"), dry_run=True, limit=1)
    assert not list(tmp_path.glob("*.zip"))
    assert capsys.readouterr().out.count("[dry-run] 1 responses") == 2


def test_default_output_name(warc_path, tmp_path, monkeypatch):
    source = make_wacz(tmp_path / "input.wacz", warc_path)
    monkeypatch.chdir(tmp_path)
    main(str(source), limit=1)
    outputs = sorted(tmp_path.glob("*.zip"))
    assert len(outputs) == 3
    assert all(p.name.startswith("input_") and "_partial_" in p.name for p in outputs)
    run_id = outputs[0].name.split("_")[1]
    with zipfile.ZipFile(tmp_path / f"input_{run_id}_partial_000.zip") as archive:
        assert all(n.split("/", 1)[0].endswith(f"_{run_id}_partial") for n in archive.namelist())


def test_nonseekable_stdin(warc_path, tmp_path, monkeypatch):
    source = make_wacz(tmp_path / "input.wacz", warc_path, 1)

    class Pipe(io.BytesIO):
        def seekable(self):
            return False

        def seek(self, *args):
            raise io.UnsupportedOperation("pipe")

    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=Pipe(source.read_bytes())))
    output = tmp_path / "stdin.zip"
    assert main("-", str(output)) == 0
    assert len(manifest(output)) == 3


@pytest.mark.parametrize("protocol", ["ia", "http"])
def test_remote_sources(warc_path, tmp_path, ia_server, protocol):
    source = make_wacz(tmp_path / "input.wacz", warc_path, 1)
    uri = ia_server.add("collection", source)
    if protocol == "http":
        uri = ia_server.download_url + "collection/input.wacz?download=true"
    output = tmp_path / "remote.zip"
    assert main(uri, str(output)) == 0
    assert len(manifest(output)) == 3


def test_signature_detection_through_fsspec(warc_path, tmp_path):
    import fsspec

    source = make_wacz(tmp_path / "input.wacz", warc_path, 1)
    uri = "memory://wacz-tests/without-extension"
    with fsspec.open(uri, "wb") as target:
        target.write(source.read_bytes())
    output = tmp_path / "detected.zip"
    assert main(uri, str(output)) == 0
    assert len(manifest(output)) == 3


@pytest.mark.parametrize("csv_stdin", [False, True])
def test_select_distinguishes_members_with_shared_warc_filename(warc_path, tmp_path, monkeypatch, csv_stdin):
    source = make_wacz(tmp_path / "input.wacz", warc_path)
    main(str(source), str(tmp_path / "full.zip"))
    # Both member WARCs advertise the same WARC-Filename and contain the same record IDs.
    rows = manifest(tmp_path / "full_001.zip")[:1]
    csv_data = io.StringIO()
    writer = csv.DictWriter(csv_data, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    selection = tmp_path / "select.csv"
    selection.write_text(csv_data.getvalue(), encoding="utf-8")
    if csv_stdin:
        monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(csv_data.getvalue().encode())))
    assert main(str(source), str(tmp_path / "selected.zip"), select="-" if csv_stdin else str(selection)) == 0
    assert manifest(tmp_path / "selected_000.zip") == []
    assert len(manifest(tmp_path / "selected_001.zip")) == 1


def test_duplicate_selection_rows_select_once(warc_path, tmp_path, capsys):
    source = make_wacz(tmp_path / "input.wacz", warc_path)
    assert main(str(source), str(tmp_path / "full.zip")) == 0
    rows = manifest(tmp_path / "full_001.zip")[:1]
    selection = tmp_path / "select.csv"
    with selection.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows + rows)
    capsys.readouterr()
    assert main(str(source), str(tmp_path / "selected.zip"), select=str(selection)) == 0
    assert "match no capture" not in capsys.readouterr().err
    assert manifest(tmp_path / "selected_000.zip") == []
    assert len(manifest(tmp_path / "selected_001.zip")) == 1


def test_select_missing_member_reports_failure(warc_path, tmp_path, capsys):
    source = make_wacz(tmp_path / "input.wacz", warc_path, 1)
    selection = tmp_path / "select.csv"
    selection.write_text("source_uri,warc_record_offset\nzip://missing.warc::input.wacz,0\n", encoding="utf-8")
    assert main(str(source), str(tmp_path / "out.zip"), select=str(selection)) == 1
    assert "selected nothing" in capsys.readouterr().err


@pytest.mark.parametrize("kind", ["warc", "wacz"])
@pytest.mark.parametrize("protocol", ["s3", "https", "local"])
def test_profile_applies_only_to_the_s3_input(warc_path, tmp_path, monkeypatch, kind, protocol):
    import warc2zip

    source = make_wacz(tmp_path / "input.wacz", warc_path, 1) if kind == "wacz" else warc_path
    prefix = {"s3": "s3://bucket/", "https": "https://example.com/", "local": ""}[protocol]
    uri = prefix + source.name
    calls = []

    def open_input(input_file, mode, **kwargs):
        calls.append((input_file, kwargs))
        return io.BytesIO(source.read_bytes())

    monkeypatch.setattr(warc2zip, "fsspec_open", open_input)
    monkeypatch.setattr(warc2zip, "get_file_size", lambda _: None)
    output = tmp_path / "out.zip"
    assert main(uri, str(output), profile="cc") == 0
    assert len(calls) == 1
    assert calls[0][0] == uri
    assert calls[0][1].get("profile") == ("cc" if protocol == "s3" else None)
    assert len(manifest(output)) == 3
