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


@pytest.mark.parametrize("count", [1, 2])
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
        assert rows[0]["source_uri"] == f"{source}/{name}"
        assert rows[0]["warc_filename"] == "test.warc.gz"
        with zipfile.ZipFile(output) as archive:
            payloads = [n for n in archive.namelist() if n.endswith("1000000.html")]
            assert bool(payloads) is not metadata_only
            assert any(n.endswith(".response.http") for n in archive.namelist()) == (output_format == "sidecar")


@pytest.mark.parametrize("selection", [None, "missing.csv"])
def test_dry_run_creates_no_outputs(warc_path, tmp_path, capsys, selection):
    source = make_wacz(tmp_path / "input.wacz", warc_path)
    assert main(str(source), str(tmp_path / "out.zip"), dry_run=True, limit=1, select=selection) == 0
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
    rows = manifest(output)
    assert len(rows) == 3
    assert rows[0]["source_uri"] == "-/archive/0/test.warc"
    selection = tmp_path / "select.csv"
    with selection.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerow(rows[0])
    assert main(str(source), str(tmp_path / "selected.zip"), select=str(selection)) == 0
    assert len(manifest(tmp_path / "selected.zip")) == 1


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
def test_select_distinguishes_members_with_shared_warcinfo_filename(warc_path, tmp_path, monkeypatch, csv_stdin):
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


@pytest.mark.parametrize("alias", [False, True])
def test_duplicate_selection_rows_select_once(warc_path, tmp_path, capsys, alias):
    source = make_wacz(tmp_path / "input.wacz", warc_path)
    assert main(str(source), str(tmp_path / "full.zip")) == 0
    rows = manifest(tmp_path / "full_001.zip")[:1]
    selection = tmp_path / "select.csv"
    with selection.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        duplicate = dict(rows[0])
        if alias:
            duplicate["source_uri"] = "s3://bucket/input.wacz/archive/1/test.warc.gz"
        writer.writerows(rows + [duplicate])
    capsys.readouterr()
    assert main(str(source), str(tmp_path / "selected.zip"), select=str(selection)) == 0
    assert "match no capture" not in capsys.readouterr().err
    assert manifest(tmp_path / "selected_000.zip") == []
    assert len(manifest(tmp_path / "selected_001.zip")) == 1


@pytest.mark.parametrize(("member_exists", "member_only"), [(False, False), (True, False), (True, True)])
def test_unmatched_selection_reports_one_warning(warc_path, tmp_path, capsys, member_exists, member_only):
    source = make_wacz(tmp_path / "input.wacz", warc_path)
    selection = tmp_path / "select.csv"
    member = "archive/0/test.warc" if member_exists else "missing.warc"
    selection.write_text(f"source_uri,warc_record_offset\n{source}/{member},99999999\n", encoding="utf-8")
    target = f"{source}/{member}" if member_only else str(source)
    assert main(target, str(tmp_path / "out.zip"), select=str(selection)) == 1
    warnings = capsys.readouterr().err
    assert warnings.count("warning:") == 1
    assert f"match no capture in {target}" in warnings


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


@pytest.mark.parametrize("dry_run", [False, True])
def test_package_without_warcs_is_rejected(warc_path, tmp_path, capsys, dry_run):
    source = make_wacz(tmp_path / "empty.wacz", warc_path, 0)
    assert main(str(source), str(tmp_path / "out.zip"), dry_run=dry_run) == 1
    assert "No WARC files" in capsys.readouterr().err
    assert not list(tmp_path.glob("*.zip"))


def test_offset_only_selection_requires_unambiguous_member(warc_path, tmp_path, capsys):
    source = make_wacz(tmp_path / "input.wacz", warc_path)
    selection = tmp_path / "select.csv"
    selection.write_text("warc_record_offset\n0\n", encoding="utf-8")
    assert main(str(source), str(tmp_path / "out.zip"), select=str(selection)) == 2
    assert "offset alone is ambiguous" in capsys.readouterr().err
    assert not list(tmp_path.glob("*.zip"))
    single = make_wacz(tmp_path / "single.wacz", warc_path, 1)
    assert main(str(single), str(tmp_path / "full.zip")) == 0
    offset = manifest(tmp_path / "full.zip")[0]["warc_record_offset"]
    selection.write_text(f"warc_record_offset\n{offset}\n", encoding="utf-8")
    assert main(str(single), str(tmp_path / "out.zip"), select=str(selection)) == 0
    assert len(manifest(tmp_path / "out.zip")) == 1


@pytest.mark.parametrize("seekable", [False, True])
def test_short_reads_detect_signature_and_seekable_input_avoids_spooling(warc_path, tmp_path, monkeypatch, seekable):
    import warc2zip

    source = make_wacz(tmp_path / "input.wacz", warc_path, 1)

    class ShortReads(io.BytesIO):
        def read(self, size=-1):
            return super().read(min(size, 2) if size >= 0 else size)

        def seekable(self):
            return seekable

    # ZIP itself expects normal file reads after detection. Use short reads for pipes.
    stream = io.BytesIO(source.read_bytes()) if seekable else ShortReads(source.read_bytes())
    monkeypatch.setattr(warc2zip, "fsspec_open", lambda *a, **kw: stream)
    monkeypatch.setattr(warc2zip, "get_file_size", lambda _: None)
    if seekable:
        def no_spool():
            pytest.fail("Seekable WACZ must not be copied to a temporary file")
        monkeypatch.setattr(warc2zip.tempfile, "TemporaryFile", no_spool)
    assert main("extensionless", str(tmp_path / "out.zip"), dry_run=True, limit=1) == 0
    assert not list(tmp_path.glob("*.zip"))


def test_zip64_metadata_is_regenerated_without_mutating_source(warc_path, tmp_path, monkeypatch):
    import struct
    import warc2zip

    # Exercise real ZIP64 headers with small fixtures instead of multi-gigabyte files.
    monkeypatch.setattr(zipfile, "ZIP64_LIMIT", 100)
    source = make_wacz(tmp_path / "input.wacz", warc_path, 1)
    with zipfile.ZipFile(source, "a") as archive:
        info = zipfile.ZipInfo("large.bin")
        info.extra = b"\xfe\xca\x03\x00abc"
        archive.writestr(info, b"x" * 200)
    with zipfile.ZipFile(source) as archive:
        member = archive.getinfo("large.bin")
        original = (member.extra, member.header_offset, member.CRC, member.compress_size)
        assert member.extra.startswith(b"\x01\x00")
        assert warc2zip.convert_wacz(archive, str(source), str(tmp_path / "out.zip")) == 0
        assert (member.extra, member.header_offset, member.CRC, member.compress_size) == original
        assert archive.read(member) == b"x" * 200
    data = (tmp_path / "out_wacz.zip").read_bytes()
    with zipfile.ZipFile(tmp_path / "out_wacz.zip") as saved:
        assert saved.read("large.bin") == b"x" * 200
        info = saved.getinfo("large.bin")
        assert b"\xfe\xca\x03\x00abc" in info.extra
        offset = info.header_offset
        name_size, extra_size = struct.unpack_from("<HH", data, offset + 26)
        extra = data[offset + 30 + name_size:offset + 30 + name_size + extra_size]
        tags = []
        while extra:
            tag, size = struct.unpack_from("<HH", extra)
            tags.append(tag)
            extra = extra[4 + size:]
        assert tags.count(1) == 1


@pytest.mark.parametrize("remote", [False, True])
def test_member_path_accepts_offset_only_selection(warc_path, tmp_path, ia_server, remote):
    source = make_wacz(tmp_path / "input.wacz", warc_path)
    assert main(str(source), str(tmp_path / "full.zip")) == 0
    offset = manifest(tmp_path / "full_001.zip")[0]["warc_record_offset"]
    selection = tmp_path / "select.csv"
    selection.write_text(f"warc_record_offset\n{offset}\n", encoding="utf-8")
    package = ia_server.add("collection", source) if remote else str(source)
    output = tmp_path / "selected.zip"
    assert main(package + "/archive/1/test.warc.gz", str(output), select=str(selection)) == 0
    rows = manifest(output)
    assert len(rows) == 1
    assert rows[0]["source_uri"] == package + "/archive/1/test.warc.gz"
    assert rows[0]["warc_filename"] == "test.warc.gz"
    assert not list(tmp_path.glob("selected_0*.zip"))


@pytest.mark.parametrize("shared_name", [False, True])
def test_member_selection_with_warc_filename_only(warc_path, tmp_path, capsys, shared_name):
    source = tmp_path / "input.wacz"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("archive/first.warc.gz", warc_path.read_bytes())
        data = gzip.decompress(warc_path.read_bytes())
        if not shared_name:
            data = data.replace(b"WARC-Filename: test.warc.gz", b"WARC-Filename: unique.warc.gz", 1)
        archive.writestr("archive/second.warc", data)
    assert main(str(source), str(tmp_path / "full.zip")) == 0
    row = manifest(tmp_path / "full_001.zip")[0]
    selection = tmp_path / "select.csv"
    selection.write_text(f"warc_filename,warc_record_offset\n{row['warc_filename']},{row['warc_record_offset']}\n",
                         encoding="utf-8")
    capsys.readouterr()
    result = main(str(source), str(tmp_path / "selected.zip"), select=str(selection))
    if shared_name:
        assert result == 2
        assert "selection names multiple WARCs" in capsys.readouterr().err
        assert not list(tmp_path.glob("selected*.zip"))
    else:
        assert result == 0
        assert manifest(tmp_path / "selected_000.zip") == []
        assert len(manifest(tmp_path / "selected_001.zip")) == 1


def test_missing_member_path_does_not_create_outputs(warc_path, tmp_path, capsys):
    source = make_wacz(tmp_path / "input.wacz", warc_path)
    assert main(str(source) + "/archive/missing.warc.gz", str(tmp_path / "out.zip")) == 1
    assert "WARC member not found" in capsys.readouterr().err
    assert not list(tmp_path.glob("*.zip"))


@pytest.mark.parametrize(("source", "package", "member"), [
    ("https://example.com/download#/archive/a.warc", "https://example.com/download", "archive/a.warc"),
    ("s3://bucket/input#/archive/a.warc", "s3://bucket/input", "archive/a.warc"),
    ("https://example.com/input.wacz/archive/test.warc.gz?token=abc", "https://example.com/input.wacz?token=abc", "archive/test.warc.gz"),
    (r"C:\archives\input.WACZ\archive\test.warc.gz", r"C:\archives\input.WACZ", "archive/test.warc.gz"),
    ("s3://bucket/input.wacz/archive/test.warc.gz", "s3://bucket/input.wacz", "archive/test.warc.gz"),
    ("https://example.com/download?name=input.wacz", "https://example.com/download?name=input.wacz", None),
])
def test_member_input_paths(source, package, member):
    from warc2zip import wacz_input_paths

    assert list(wacz_input_paths(source)) == ([(package, member)] if member is not None else [])


@pytest.mark.parametrize("seekable", [False, True])
def test_truncated_wacz_returns_failure(warc_path, tmp_path, monkeypatch, capsys, seekable):
    import warc2zip

    source = make_wacz(tmp_path / "input.wacz", warc_path, 1)
    data = source.read_bytes()

    class Truncated(io.BytesIO):
        size = len(data)

        def seekable(self):
            return seekable

    monkeypatch.setattr(warc2zip, "fsspec_open", lambda *a, **kw: Truncated(data[:-30]))
    assert main("input.wacz", str(tmp_path / "out.zip")) == 1
    assert "incomplete wacz" in capsys.readouterr().err.lower()
    assert not list(tmp_path.glob("*.zip"))


@pytest.mark.parametrize(("member_only", "extensionless"), [(False, False), (True, False), (False, True)])
def test_merged_selection_ignores_other_inputs(warc_path, tmp_path, capsys, member_only, extensionless):
    source = make_wacz(tmp_path / ("input" if extensionless else "input.wacz"), warc_path)
    assert main(str(source), str(tmp_path / "full.zip")) == 0
    rows = manifest(tmp_path / "full_001.zip")[:1]
    # Other packages can contain the same member paths, offsets and record IDs.
    other = tmp_path / ("other" if extensionless else "other.wacz")
    foreign = [dict(row, source_uri=row["source_uri"].replace(str(source) + "/", str(other) + "/"))
               for row in manifest(tmp_path / "full_001.zip")]
    foreign += [dict(rows[0], source_uri="other.warc.gz", warc_filename="other.warc.gz")]
    foreign += [dict(rows[0], source_uri="", warc_filename="unrelated.warc.gz")]
    foreign += [dict(rows[0], source_uri="another.warc.gz", warc_filename="")]
    if member_only:
        foreign += manifest(tmp_path / "full_000.zip")
    selection = tmp_path / "select.csv"
    with selection.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows + foreign)
    capsys.readouterr()
    input_path = str(source) + ("/archive/1/test.warc.gz" if member_only else "")
    assert main(input_path, str(tmp_path / "selected.zip"), select=str(selection)) == 0
    messages = capsys.readouterr().err
    assert "match no capture" not in messages
    assert messages.count("note:") == 1
    assert f"note: {len(foreign)} row(s) name another WARC or WACZ and were not selected" in messages
    assert f"{other.name}: 3" in messages
    if member_only:
        assert "archive/0/test.warc: 3" in messages
    assert len(manifest(tmp_path / ("selected.zip" if member_only else "selected_001.zip"))) == 1
    if not member_only:
        assert manifest(tmp_path / "selected_000.zip") == []


@pytest.mark.parametrize("backend", ["local", "http", "s3"])
@pytest.mark.parametrize("member_only", [False, True])
def test_real_file_inside_wacz_named_directory(warc_path, tmp_path, ia_server, monkeypatch, backend, member_only):
    import fsspec
    import warc2zip

    directory = ia_server.directory / "folder.wacz"
    directory.mkdir()
    if member_only:
        source = make_wacz(directory / "input.wacz", warc_path)
        suffix = "/archive/1/test.warc.gz"
    else:
        source = directory / "test.warc.gz"
        source.write_bytes(warc_path.read_bytes())
        suffix = ""
    if backend == "local":
        uri = str(source)
    elif backend == "http":
        uri = ia_server.download_url + "folder.wacz/" + source.name
    else:
        uri = "s3://bucket/folder.wacz/" + source.name
        with fsspec.open("memory://" + uri[5:], "wb") as stream:
            stream.write(source.read_bytes())
        monkeypatch.setattr(warc2zip, "fsspec_open", lambda path, mode, **kw: fsspec.open("memory://" + path[5:], mode))
        monkeypatch.setattr(warc2zip, "get_file_size", lambda _: None)
    output = tmp_path / "out.zip"
    assert main(uri + suffix, str(output), profile="test") == 0
    rows = manifest(output)
    assert len(rows) == 3
    assert rows[0]["source_uri"] == uri + suffix


@pytest.mark.parametrize("error", [PermissionError("denied"), OSError("connection failed")])
def test_path_fallback_preserves_access_or_connection_errors(tmp_path, monkeypatch, error):
    import warc2zip

    calls = []

    def open_input(path, *args, **kwargs):
        calls.append(path)
        raise error

    monkeypatch.setattr(warc2zip, "fsspec_open", open_input)
    with pytest.raises(type(error), match=str(error)):
        main("https://example.com/input.wacz/archive/test.warc.gz", str(tmp_path / "out.zip"))
    expected = ["https://example.com/input.wacz/archive/test.warc.gz"]
    if isinstance(error, PermissionError):
        expected.append("https://example.com/input.wacz")
    assert calls == expected


@pytest.mark.parametrize("protocol", ["https", "s3"])
def test_member_path_falls_back_after_access_denied(warc_path, tmp_path, monkeypatch, protocol):
    import warc2zip

    source = make_wacz(tmp_path / "input.wacz", warc_path, 1)
    package = f"{protocol}://example/input.wacz"
    input_path = package + "/archive/0/test.warc"
    calls = []

    def open_input(path, mode, **kwargs):
        calls.append((path, kwargs.get("profile")))
        if path != package:
            raise PermissionError(path)
        return io.BytesIO(source.read_bytes())

    monkeypatch.setattr(warc2zip, "fsspec_open", open_input)
    monkeypatch.setattr(warc2zip, "get_file_size", lambda _: None)
    output = tmp_path / "out.zip"
    assert main(input_path, str(output), profile="test") == 0
    assert len(manifest(output)) == 3
    profile = "test" if protocol == "s3" else None
    assert calls == [(input_path, profile), (package, profile)]


def test_no_candidate_opens_preserves_original_access_error(tmp_path, monkeypatch):
    import warc2zip

    original = PermissionError("original access denied")
    input_path = "s3://bucket/folder.wacz/input.wacz/archive/test.warc.gz"
    calls = []

    def open_input(path, mode, **kwargs):
        calls.append(path)
        if path == input_path:
            raise original
        raise FileNotFoundError(path)

    monkeypatch.setattr(warc2zip, "fsspec_open", open_input)
    with pytest.raises(PermissionError) as caught:
        main(input_path, str(tmp_path / "out.zip"))
    assert caught.value is original
    assert calls == [input_path, "s3://bucket/folder.wacz/input.wacz", "s3://bucket/folder.wacz"]


@pytest.mark.parametrize("case", ["duplicate", "unreached_limit", "reached_limit", "source_name", "header_name", "wrong_id", "foreign"])
def test_selection_matches_standalone_warc_behavior(warc_path, tmp_path, capsys, case):
    from warc2zip import input_basename

    package = make_wacz(tmp_path / "input.wacz", warc_path, 1)
    for label, source in (("warc", warc_path), ("wacz", package)):
        full = tmp_path / f"{label}-full.zip"
        assert main(str(source), str(full), metadata_only=True) == 0
        row = manifest(full)[0]
        rows = [row]
        options = {}
        if case == "duplicate":
            rows.append(dict(row, warc_record_id=""))
        elif case in ("unreached_limit", "reached_limit"):
            rows.append(dict(row, warc_record_offset="99999999"))
            options["limit"] = 100 if case == "unreached_limit" else 1
        elif case == "source_name":
            rows = [dict(row, source_uri=input_basename(row["source_uri"]), warc_filename="other.warc.gz")]
        elif case == "header_name":
            rows = [dict(row, source_uri="renamed.warc.gz")]
        elif case == "wrong_id":
            rows = [dict(row, warc_record_id="<urn:uuid:wrong>")]
        else:
            rows = [dict(row, source_uri="other.warc.gz", warc_filename="other.warc.gz")]
        selection = tmp_path / f"{label}-select.csv"
        with selection.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(row))
            writer.writeheader()
            writer.writerows(rows)
        capsys.readouterr()
        output = tmp_path / f"{label}-selected.zip"
        assert main(str(source), str(output), select=str(selection), **options) == int(case in ("unreached_limit", "wrong_id", "foreign"))
        assert len(manifest(output)) == (0 if case in ("wrong_id", "foreign") else 1)
        messages = capsys.readouterr().err
        assert ("match no capture" in messages) == (case == "unreached_limit")


@pytest.mark.parametrize("package_name", [
    "input.wacz?token=abc", "input%20file?token=abc", "download?filename=input.wacz",
])
def test_member_uri_escapes_special_characters(warc_path, tmp_path, monkeypatch, package_name):
    import warc2zip

    package = f"https://example.com/{package_name}"
    member = "archive/file #?%.warc.gz"
    source = tmp_path / "input.wacz"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr(member, warc_path.read_bytes())

    def open_input(path, *args, **kwargs):
        assert path == package
        return io.BytesIO(source.read_bytes())

    monkeypatch.setattr(warc2zip, "fsspec_open", open_input)
    monkeypatch.setattr(warc2zip, "get_file_size", lambda _: None)
    full = tmp_path / "full.zip"
    assert main(package, str(full)) == 0
    member_uri = manifest(full)[0]["source_uri"]
    assert member_uri == f"{package}#/archive/file%20%23%3F%25.warc.gz"
    assert main(member_uri, str(tmp_path / "selected.zip")) == 0
    selection = tmp_path / "select.csv"
    rows = manifest(full)[:1]
    with selection.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    assert main(package, str(tmp_path / "subset.zip"), select=str(selection)) == 0
    assert len(manifest(tmp_path / "subset.zip")) == 1


@pytest.mark.parametrize("source_name", ["result_wacz.zip", "result_000.zip"])
def test_generated_output_cannot_overwrite_package(warc_path, tmp_path, capsys, source_name):
    source = make_wacz(tmp_path / source_name, warc_path)
    original = source.read_bytes()
    assert main(str(source), str(tmp_path / "result.zip")) == 1
    assert "overwrite" in capsys.readouterr().err
    assert source.read_bytes() == original
    assert {path.name for path in tmp_path.glob("*.zip")} == {source.name}


@pytest.mark.parametrize("uri", [False, True])
def test_standalone_warc_input_is_not_overwritten(warc_path, uri):
    original = warc_path.read_bytes()
    source = warc_path.as_uri() if uri else str(warc_path)
    assert main(source, str(warc_path)) == 1
    assert warc_path.read_bytes() == original
