"""Request association with links in either direction and either record order."""

import csv
import io
import zipfile

import pytest
from warcio.statusandheaders import StatusAndHeaders
from warcio.warcwriter import WARCWriter

from warc2zip import main


def write_archive(path, direction, request_first, capture_type):
    with path.open("wb") as stream:
        writer = WARCWriter(stream, gzip=True)
        writer.write_record(writer.create_warcinfo_record("links.warc.gz", {"software": "link-tests"}))
        for index in range(2):
            capture_id = f"<urn:uuid:capture-{index}>"
            request_id = f"<urn:uuid:request-{index}>"
            headers = {"WARC-Record-ID": capture_id}
            if direction in ("response", "both"):
                headers["WARC-Concurrent-To"] = request_id
            request_headers = {"WARC-Record-ID": request_id}
            if direction in ("request", "both"):
                request_headers["WARC-Concurrent-To"] = capture_id
            uri = f"https://example.com/{index}"
            capture = writer.create_warc_record(
                uri, capture_type, payload=io.BytesIO(b"page"),
                http_headers=StatusAndHeaders("200 OK", [("Content-Type", "text/html")], protocol="HTTP/1.1"),
                warc_headers_dict=headers,
            )
            request = writer.create_warc_record(
                uri, "request",
                http_headers=StatusAndHeaders(f"GET /{index} HTTP/1.1", [("Host", "example.com")], is_http_request=True),
                warc_headers_dict=request_headers,
            )
            for record in ((request, capture) if request_first else (capture, request)):
                writer.write_record(record)
    return path


def rows(archive, name):
    member = next(n for n in archive.namelist() if n.endswith("/" + name))
    return list(csv.DictReader(io.StringIO(archive.read(member).decode())))


@pytest.mark.parametrize("direction", ["request", "response", "both"])
@pytest.mark.parametrize("request_first", [False, True])
@pytest.mark.parametrize("capture_type", ["response", "revisit"])
@pytest.mark.parametrize("output_format", ["flat", "sidecar"])
def test_requests_link_without_duplicates(tmp_path, capsys, direction, request_first, capture_type, output_format):
    source = write_archive(tmp_path / "links.warc.gz", direction, request_first, capture_type)
    output = tmp_path / "out.zip"
    assert main(str(source), str(output), output_format=output_format) == 0
    assert "capture(s) that have no response record" not in capsys.readouterr().err
    with zipfile.ZipFile(output) as archive:
        requests = rows(archive, "request_warc_headers.csv")
        ids = [r["header_value"] for r in requests if r["header_name"] == "warc_record_id"]
        assert ids == ["<urn:uuid:request-0>", "<urn:uuid:request-1>"]
        targets = [r["header_value"] for r in rows(archive, "request_http_headers.csv") if r["header_name"] == "request_target"]
        assert targets == ["/0", "/1"]
        if output_format == "sidecar":
            assert sum(n.endswith(".request.warc") for n in archive.namelist()) == 2


@pytest.mark.parametrize("request_first", [False, True])
@pytest.mark.parametrize("capture_type", ["response", "revisit"])
def test_request_links_respect_selection(tmp_path, capsys, request_first, capture_type):
    source = write_archive(tmp_path / "links.warc.gz", "request", request_first, capture_type)
    full = tmp_path / "full.zip"
    main(str(source), str(full))
    with zipfile.ZipFile(full) as archive:
        offset = rows(archive, "manifest.csv")[1]["warc_record_offset"]
    subset = tmp_path / "subset.csv"
    subset.write_text("warc_record_offset\n" + offset + "\n")
    selected = tmp_path / "selected.zip"
    assert main(str(source), str(selected), select=str(subset)) == 0
    captured = capsys.readouterr()
    assert "capture(s) that have no response record" not in captured.err
    assert "1 requests" in captured.out
    with zipfile.ZipFile(selected) as archive:
        expected_name = "1000001.revisit" if capture_type == "revisit" else "1000001.html"
        assert [row["filename"] for row in rows(archive, "manifest.csv")] == [expected_name]
        ids = [r["header_value"] for r in rows(archive, "request_warc_headers.csv") if r["header_name"] == "warc_record_id"]
        assert ids == ["<urn:uuid:request-1>"]


def test_unrelated_request_is_not_joined_by_url(tmp_path, capsys):
    source = write_archive(tmp_path / "links.warc.gz", "none", False, "response")
    output = tmp_path / "out.zip"
    main(str(source), str(output))
    assert "2 request" in capsys.readouterr().err
    with zipfile.ZipFile(output) as archive:
        assert rows(archive, "request_warc_headers.csv") == []
