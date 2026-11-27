# Exploring Work in a Warming World with warc2zip

[All tutorials](README.md)

[warc2zip](../README.md) converts web archives into ZIP files containing the captured
content and CSV files with its metadata. This tutorial explores York University's
[Work in a Warming World (W3) website archive](https://yorkspace.library.yorku.ca/items/957eb908-4e4b-43aa-a667-65220f50e6c0),
captured on November 19, 2021. The archive is about **78 MB**. We will examine its
headers and find five documents about work and climate change.

A WARC stores captured web content together with information such as its original
URLs, capture dates, and HTTP headers. A WACZ packages WARCs and supporting files
together. warc2zip reads both formats and makes their content and metadata
accessible through ordinary files and spreadsheets.

You will learn to:

- Prepare the archive and extract its metadata.
- Analyze the captures and their content types.
- Choose a group of documents and save their content.
- Examine the documents and their connections.

You can follow along with a spreadsheet program for the CSV values and a PDF
reader for the documents. A text editor also works for viewing CSV files.
No programming is required.

## Task 1: Prepare the files

### Install warc2zip

warc2zip is available on PyPI with `pip install warc2zip`. For the latest version
(with WACZ support), clone this repository and install from its root folder as shown below.
Alternatively, download the sources as a ZIP from GitHub and extract them.

To get started, open a terminal in the repository's root folder.

We recommend using [uv](https://docs.astral.sh/uv/getting-started/installation/)
to create and activate a Python environment:

```sh
uv venv --python 3.12 --seed && source .venv/bin/activate
```

> [!NOTE]
> On Windows, use Command Prompt and replace `source .venv/bin/activate` with
> `.venv\Scripts\activate.bat` in the command above.

With the environment active, you can install warc2zip from the repository's root folder:

```sh
pip install .
```

### Download the archive

Create a folder named `warming-tutorial` wherever you like, then switch to it
in the same terminal. Run the remaining commands from that folder with the
Python environment active.

Download [Warming-2021-11-19.wacz](https://yorkspace.library.yorku.ca/bitstreams/1f3e2b0c-0713-430e-88de-44556e958f2d/download)
into `warming-tutorial`. There is no need to unpack it, since warc2zip reads
the WACZ directly.

### Optional: look inside the WACZ

A WACZ is a ZIP container. To inspect its files, make a copy of the downloaded
archive, change the copy's extension from `.wacz` to `.zip`, and extract it into
`unpacked`. The WARC is at `unpacked/archive/data.warc.gz`. You can leave its
`.gz` compression in place if you want to process it separately with warc2zip.

### Prepare the metadata

Run warc2zip with `--metadata-only` to extract the headers and a capture inventory
without writing the content files:

```sh
warc2zip Warming-2021-11-19.wacz --metadata-only --output metadata.zip
```

The command creates `metadata.zip` with the capture inventory and header tables,
and `metadata_wacz.zip` with the WACZ's supporting files. We will use
`metadata.zip` for the analysis.

Extract `metadata.zip` into `metadata`, then open the generated folder inside it.
Its generated name differs between runs. Copy `manifest.csv` into `warming-tutorial`
and keep the other CSV files in their generated metadata folder.

`--metadata-only` still reads the whole archive. The later selection step reads it again.

The metadata files contain:

| File | Contents |
| --- | --- |
| `manifest.csv` | One row per response or revisit capture, including URL, date, content type, and status. |
| `response_http_headers.csv` | HTTP headers returned by the web server. |
| `response_warc_headers.csv` | WARC headers and capture locations. |
| `request_http_headers.csv` | HTTP request headers sent when the capture was made. |
| `warcinfo.csv` | Information about the archive. |

The header tables contain several rows per capture, so their row counts will be
larger than the manifest's.

## Task 2: Analyze the headers and inventory

### Open the inventory

Open `manifest.csv` in a spreadsheet program or text editor. Its first row contains
the column names. The remaining rows describe the captures. The CSV files use UTF-8
text and commas to separate values.

### Count the captures

A spreadsheet program can count how often each value in `warc_type` occurs.
For this archive, the result is:

| Capture type | Count |
| --- | ---: |
| response | 1,139 |
| revisit | 3,980 |
| **Total** | **5,119** |

Most captures are revisits. A **response** records the server's reply, which may include a body. A **revisit** records another capture of content already stored earlier. Its `.revisit` filename is an identifier rather than a separate content file.

These **5,119 manifest rows** describe captures. Counting the separate requests and archive information as well, the WARC contains **10,239 records** in total.

Counting the values in `detected_mime_type` shows which content types were captured.
Some of the results are:

| Content type | Captures, including revisits |
| --- | ---: |
| `image/jpeg` | 1,830 |
| `application/javascript` | 1,420 |
| `text/css` | 670 |
| `image/png` | 314 |
| `text/html` | 307 |
| `application/pdf` | 13 |

The website's images, scripts, and styles account for much of the activity. The 13 PDF entries are a manageable starting point for exploring the documents.

### Check a response header

In `response_http_headers.csv`, find the row where `filename` is `1000403.pdf`
and `header_name` is `content_type`.

In that row, `header_value` is `application/pdf`, the content type reported by the server. The same filename in `manifest.csv` links this header to the document's original URL.

The `filename` column also connects the document to its request headers in
`request_http_headers.csv`. For `1000403.pdf`, `request_target` gives the path
requested on the original website. Together, the request and response headers
show what was requested and how the server replied, with the same filename
linking both to the PDF.

## Task 3: Choose the documents

Start with successfully captured PDFs. In `manifest.csv`, find the rows where
`detected_mime_type` is `application/pdf` and `http_status_code` is `200`.

There are **13 rows**. Before saving the documents, compare `warc_type` and `payload_size`. Two entries for the English conference booklet illustrate the difference:

| Filename | WARC type | HTTP status | Stored content bytes |
| --- | --- | ---: | ---: |
| `1000589.pdf` | response | 200 | 1,568,642 |
| `1000590.revisit` | revisit | 200 | 0 |

Both captures have status `200`, yet only one stores the PDF. **HTTP status describes the web response. WARC type describes how the capture was stored.** HTTP `200` can therefore appear on a revisit with no stored body.

Look at `warc_refers_to_target_uri` and `warc_refers_to_date` on the revisit row. They point to the document URL and the earlier capture's `warc_date`. The zero-byte value does not mean the PDF was empty.

In `response_warc_headers.csv`, find the row where `filename` is `1000590.revisit`
and `header_name` is `warc_profile`. Its `header_value` ends in
`identical-payload-digest`, meaning the captured content matched an earlier copy.

To select the stored PDFs, we need all three values below:

| Column | Value | Meaning |
| --- | --- | --- |
| `detected_mime_type` | `application/pdf` | PDF captures |
| `http_status_code` | `200` | Successful responses |
| `warc_type` | `response` | Captures that store the PDF body |

**Five rows** have all three values. The other eight are revisits and do not
represent additional stored PDFs.

## Task 4: Save the selected documents

The `warc_record_offset` values identify where the five selected captures start in
the WARC. A selection CSV can contain just this column, including its heading.
This example contains one WARC, so the offsets identify the captures within it.

Save the values as `subset.csv` in `warming-tutorial`. You can create the file in a
text editor or save the relevant column from a spreadsheet program. It should contain
only this heading and these five values, with the numbers unchanged:

```
warc_record_offset
1630441
6515746
6569005
10552325
19534709
```

Run warc2zip with `--select` and the same input used to create the metadata:

```sh
warc2zip Warming-2021-11-19.wacz --select subset.csv --output pdfs.zip
```

The output should include `Selected 5 of 5 row(s)`. Extract `pdfs.zip` into `pdfs`
and open the generated folder inside it. With WACZ input, an additional
`pdfs_wacz.zip` contains the supporting files. The selected PDFs are in `pdfs.zip`.

### Check the saved PDFs

The selection contains five PDFs totaling about **7 MB**. The filenames stay
the same as in the original manifest, even when only selected captures are converted:

| Filename | Document | PDF pages |
| --- | --- | ---: |
| `1000403.pdf` | Conference speaker biography | 3 |
| `1000587.pdf` | Summary of a 2013 conference presentation | 1 |
| `1000589.pdf` | English program and abstracts for the 2013 W3 conference | 43 |
| `1000641.pdf` | French program and abstracts for the same conference | 55 |
| `1003024.pdf` | *What Do We Know? What Do We Need to Know?*, a research review on work and climate change in Canada | 279 |

The manifest from the corresponding conversion maps these filenames to the original
URLs and record IDs. These are archived copies. Saving them does not fetch current
copies from the original website.

## The documents in context

The collection includes a research review, conference programs, and supporting material.
Together, they offer several ways to explore how work and climate change were discussed at the time.

The research review's cover dates it to **December 2010**, the conference took place in **2013**,
and the website capture is from **2021**. The archive preserves several layers of time in the same collection.

Further information: [warc2zip README](../README.md) and
[Introducing warc2zip](https://commoncrawl.org/blog/introducing-warc2zip).
Rights information is available on the
[YorkSpace item page](https://yorkspace.library.yorku.ca/items/957eb908-4e4b-43aa-a667-65220f50e6c0).
