"""Associate adjacent request/response records when explicit links are absent."""

import io
import zipfile

import pytest
from warcio.statusandheaders import StatusAndHeaders
from warcio.warcwriter import WARCWriter

from test_request_links import rows
from warc2zip import main


def write_archive(path, *, software="OtherWriter 1.0",
                  mismatch=None, request_first=True):
    with path.open("wb") as stream:
        writer = WARCWriter(stream, gzip=True)
        writer.write_record(writer.create_warcinfo_record("news.warc.gz", {"software": software}))
        for index in range(2):
            uri = f"https://example.com/{index}"
            date = "2025-11-01T00:45:49Z"
            request_headers = {
                "WARC-Record-ID": f"<urn:uuid:request-{index}>", "WARC-Target-URI": uri,
                "WARC-Date": date, "WARC-IP-Address": "192.0.2.1",
            }
            response_headers = {"WARC-Record-ID": f"<urn:uuid:response-{index}>", "WARC-Date": date}
            if mismatch == "date":
                request_headers["WARC-Date"] = "2025-11-01T00:45:48Z"
            elif mismatch == "uri":
                request_headers["WARC-Target-URI"] = "https://example.com/other"
            elif mismatch == "request_link":
                request_headers["WARC-Concurrent-To"] = "<urn:uuid:other-response>"
            elif mismatch == "response_link":
                response_headers["WARC-Concurrent-To"] = "<urn:uuid:other-request>"
            request = writer.create_warc_record(
                request_headers["WARC-Target-URI"], "request", warc_headers_dict=request_headers,
                http_headers=StatusAndHeaders(f"GET /{index} HTTP/1.1", [("Host", "example.com")],
                                               is_http_request=True),
            )
            response = writer.create_warc_record(
                uri, "response", warc_headers_dict=response_headers, payload=io.BytesIO(b"page"),
                http_headers=StatusAndHeaders("200 OK", [("Content-Type", "text/html")], protocol="HTTP/1.1"),
            )
            records = (request, response) if request_first else (response, request)
            writer.write_record(records[0])
            if mismatch == "separated":
                writer.write_record(writer.create_warcinfo_record("news.warc.gz", {"software": software}))
            writer.write_record(records[1])
    return path


@pytest.mark.parametrize("software", ["OtherWriter 1.0", "StormCrawler 1.18 https://stormcrawler.net/"])
@pytest.mark.parametrize("output_format", ["flat", "sidecar"])
@pytest.mark.parametrize("mode", ["full", "metadata", "limit", "selection"])
def test_adjacent_pairs(tmp_path, capsys, software, output_format, mode):
    source = write_archive(tmp_path / "news.warc.gz", software=software)
    output = tmp_path / "out.zip"
    options = {"output_format": output_format}
    expected = ["1000000.html", "1000001.html"]
    if mode == "metadata":
        options["metadata_only"] = True
    elif mode == "limit":
        options["limit"] = 1
        expected = expected[:1]
    elif mode == "selection":
        assert main(str(source), str(tmp_path / "full.zip")) == 0
        capsys.readouterr()
        with zipfile.ZipFile(tmp_path / "full.zip") as full:
            offset = rows(full, "manifest.csv")[1]["warc_record_offset"]
        selection = tmp_path / "subset.csv"
        selection.write_text("warc_record_offset\n" + offset + "\n")
        options["select"] = str(selection)
        expected = expected[1:]
    assert main(str(source), str(output), **options) == 0
    captured = capsys.readouterr()
    assert "Warning:" not in captured.err
    assert f"{len(expected)} requests" in captured.out
    with zipfile.ZipFile(output) as archive:
        assert [row["filename"] for row in rows(archive, "manifest.csv")] == expected
        targets = {row["filename"]: row["header_value"] for row in rows(archive, "request_http_headers.csv")
                   if row["header_name"] == "request_target"}
        assert targets == {name: f"/{int(name.split('.')[0]) - 1000000}" for name in expected}
        # Association does not add headers that were absent from the source records.
        for table in ("response_warc_headers.csv", "request_warc_headers.csv"):
            assert not any(row["header_name"] == "warc_concurrent_to" for row in rows(archive, table))
        if output_format == "sidecar":
            assert sum(name.endswith(".request.warc") for name in archive.namelist()) == len(expected)


@pytest.mark.parametrize("options", [
    {"mismatch": "date"}, {"mismatch": "uri"}, {"mismatch": "request_link"},
    {"mismatch": "response_link"}, {"mismatch": "separated"}, {"request_first": False},
])
def test_other_layouts_are_not_inferred(tmp_path, capsys, options):
    source = write_archive(tmp_path / "news.warc.gz", **options)
    output = tmp_path / "out.zip"
    assert main(str(source), str(output)) == 0
    assert "2 request" in capsys.readouterr().err
    with zipfile.ZipFile(output) as archive:
        assert rows(archive, "request_http_headers.csv") == []


def test_later_explicit_link_takes_priority(tmp_path, capsys):
    source = tmp_path / "priority.warc.gz"
    with source.open("wb") as stream:
        writer = WARCWriter(stream, gzip=True)
        headers = {"WARC-Date": "2025-11-01T00:45:49Z"}
        request = writer.create_warc_record(
            "https://example.com/", "request",
            warc_headers_dict={**headers, "WARC-Record-ID": "<urn:uuid:request>"},
            http_headers=StatusAndHeaders("GET / HTTP/1.1", [("Host", "example.com")], is_http_request=True),
        )
        writer.write_record(request)
        for index in range(2):
            response_headers = {**headers, "WARC-Record-ID": f"<urn:uuid:response-{index}>"}
            if index == 1:
                response_headers["WARC-Concurrent-To"] = "<urn:uuid:request>"
            writer.write_record(writer.create_warc_record(
                "https://example.com/", "response", warc_headers_dict=response_headers,
                payload=io.BytesIO(b"page"),
                http_headers=StatusAndHeaders("200 OK", [("Content-Type", "text/html")], protocol="HTTP/1.1"),
            ))
    output = tmp_path / "out.zip"
    assert main(str(source), str(output)) == 0
    assert "Warning:" not in capsys.readouterr().err
    with zipfile.ZipFile(output) as archive:
        targets = [row for row in rows(archive, "request_http_headers.csv") if row["header_name"] == "request_target"]
        assert [(row["filename"], row["header_value"]) for row in targets] == [("1000001.html", "/")]
