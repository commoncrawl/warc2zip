# Exploring Work in a Warming World with warc2zip

[All tutorials](README.md)

A web archive can hold thousands of captures, but how do we find the documents
inside it? [warc2zip](../README.md) turns the captured content and its metadata
into ordinary files that we can examine without writing Python code.

In this tutorial, we'll use York University's
[Work in a Warming World (W3) website archive](https://yorkspace.library.yorku.ca/items/957eb908-4e4b-43aa-a667-65220f50e6c0),
captured on November 19, 2021. The archive is about **78 MB**. Our goal is to find
and save five PDFs about work and climate change, using the archive's metadata
to understand what was captured.

A WARC stores captured web content together with information such as its original
URLs, capture dates, and HTTP headers. A WACZ packages WARCs and supporting files
together. warc2zip reads the WARCs inside the WACZ and saves their content and
metadata in a ZIP. The WACZ's supporting files go into a separate ZIP.

```mermaid
flowchart LR
    archive["WACZ archive"] --> converter["warc2zip"]
    converter --> captures["ZIP: captured files and CSV metadata"]
    converter --> supporting["ZIP: supporting WACZ files"]
```

We'll work through four steps:

1. Set up warc2zip and extract the archive's metadata.
2. Look at the captures and follow a document through the header tables.
3. Find out which PDF captures contain stored content.
4. Save the five documents and look at them in context.

You can follow along with a spreadsheet program for the CSV values and a PDF
reader for the documents. A text editor also works for viewing CSV files.
No programming is required. The commands below run in a terminal on Windows,
macOS, or Linux.

Let's get started.

## Task 1: Prepare the files

### Install warc2zip

First, we'll set up warc2zip so that we can read the archive.

warc2zip is available on PyPI with `pip install warc2zip`. For the latest version
(with WACZ support), clone this repository and install from its root folder as shown below.
Alternatively, download the sources as a ZIP from GitHub and extract them.

To get started, open a terminal in the repository's root folder.

We recommend using [uv](https://docs.astral.sh/uv/getting-started/installation/)
to create and activate a Python environment. This keeps the installation separate
from other Python tools:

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

Before saving any documents, let's see what's in the archive. The
`--metadata-only` option creates an inventory of the captures and tables of their
headers, without writing the captured content files:

```sh
warc2zip Warming-2021-11-19.wacz --metadata-only --output metadata.zip
```

The command creates `metadata.zip` with the capture inventory and header tables,
and `metadata_wacz.zip` with the WACZ's supporting files. We will use
`metadata.zip` for the analysis.

Extract `metadata.zip` into `metadata`, then open the generated folder inside it.
Its generated name differs between runs. Copy `manifest.csv` into `warming-tutorial`
so that it's easy to find, and keep the other CSV files in their generated folder.
We'll use the inventory first, then look at the headers for one document.

`--metadata-only` still reads the whole archive. The later selection step reads it again.

The metadata files contain:

| File | Contents |
| --- | --- |
| `manifest.csv` | One row per response or revisit capture, including URL, date, content type, and status. |
| `response_http_headers.csv` | HTTP headers returned by the web server. |
| `response_warc_headers.csv` | WARC headers and capture locations. |
| `request_http_headers.csv` | HTTP request headers sent when the capture was made. |
| `warcinfo.csv` | Information about the archive. |

The inventory has one row per capture. The header tables have one row per header,
so a capture can appear on several rows. The `filename` column lets us follow the
same capture across the tables.

## Task 2: Analyze the headers and inventory

### Open the inventory

Let's open `manifest.csv` in a spreadsheet program or text editor. Its first row
contains the column names, and each remaining row describes a response or revisit
capture. The CSV files use UTF-8 text and commas to separate values.

For now, we'll focus on `warc_type`, which tells us how a capture was stored, and
`detected_mime_type`, which describes its content type.

### Count the captures

What kinds of captures are in this archive? A spreadsheet program can count how
often each value in `warc_type` occurs. For our example, the counts are:

| Capture type | Count |
| --- | ---: |
| response | 1,139 |
| revisit | 3,980 |
| **Total** | **5,119** |

Most captures are revisits. A **response** records the server's reply, which may
include a body. A **revisit** records another capture of content already stored
earlier. Its `.revisit` filename identifies the capture, but does not refer to a
separate content file. We'll see why this matters when we choose the PDFs.

The **5,119 manifest rows** describe the response and revisit captures. Adding
the requests and archive information gives **10,239 records** in the WARC.

Counting the values in `detected_mime_type` shows which content types were captured.
Here are some of the counts:

| Content type | Captures, including revisits |
| --- | ---: |
| `image/jpeg` | 1,830 |
| `application/javascript` | 1,420 |
| `text/css` | 670 |
| `image/png` | 314 |
| `text/html` | 307 |
| `application/pdf` | 13 |

Images, scripts, and styles account for many of the captures. The **13 PDF
captures** give us a small group to examine more closely.

### Follow one capture through the tables

Let's take one of those PDFs, `1000403.pdf`, and look at the information stored
alongside it. In `response_http_headers.csv`, the row with that `filename` and
`content_type` as its `header_name` looks like this:

| filename | header_name | header_value |
| --- | --- | --- |
| `1000403.pdf` | `content_type` | `application/pdf` |

Here, `header_value` is the content type reported by the server. The same
`filename` in `manifest.csv` connects this header to the document's original URL.

The `filename` column also connects the document to its request headers in
`request_http_headers.csv`. For `1000403.pdf`, `request_target` gives the path
requested on the original website. Together, the request and response headers
show what was requested and how the server replied, with the same filename
linking both to the PDF.

```mermaid
flowchart TD
    capture["Capture: 1000403.pdf"] --> inventory["manifest.csv: original URL"]
    capture --> request["Request headers: what was requested"]
    capture --> response["Response headers: how the server replied"]
```

## Task 3: Choose the documents

Now that we can connect a capture to its metadata, let's choose the documents to
save. In `manifest.csv`, the rows where `detected_mime_type` is `application/pdf`
and `http_status_code` is `200` give us **13 PDF captures**.

Does that mean there are 13 PDFs to save? To find out, we can compare `warc_type`
and `payload_size`. These two rows describe captures of the English conference
booklet:

| Filename | WARC type | HTTP status | Stored content bytes |
| --- | --- | ---: | ---: |
| `1000589.pdf` | response | 200 | 1,568,642 |
| `1000590.revisit` | revisit | 200 | 0 |

Both captures have status `200`, yet only the response stores the PDF body. The
revisit points to an earlier capture of the same content:

```mermaid
flowchart LR
    revisit["Revisit: 1000590.revisit<br/>0 stored content bytes"] -->|"refers to"| original["Response: 1000589.pdf<br/>1,568,642 stored content bytes"]
```

**HTTP status describes the web response. WARC type describes how the capture was
stored.** A successful HTTP response can therefore appear as a revisit with no
stored body.

On the revisit row, `warc_refers_to_target_uri` and `warc_refers_to_date` identify
the document URL and the earlier capture's date. The zero-byte value tells us that
this revisit did not store another copy of the PDF.

We can also see this in `response_warc_headers.csv`. For `1000590.revisit`, the
`warc_profile` header has a value ending in `identical-payload-digest`. This tells
us that the captured content matched an earlier copy.

For our selection, we want the captures that store the PDFs themselves. These
have all three values below:

| Column | Value | Meaning |
| --- | --- | --- |
| `detected_mime_type` | `application/pdf` | PDF captures |
| `http_status_code` | `200` | Successful responses |
| `warc_type` | `response` | Captures that store the PDF body |

**Five rows** have all three values. The other eight are revisits and do not
represent additional stored PDFs.

## Task 4: Save the selected documents

We now have five captures to save. How do we tell warc2zip which ones they are?
The `warc_record_offset` column gives each capture's starting position in the
WARC. Because our example contains just one WARC, those positions are enough to
identify the captures for a selection.

The five rows we chose have the offsets below. Save them as `subset.csv` in
`warming-tutorial`, either with a text editor or from a spreadsheet program.
Include the column heading and keep the numbers unchanged:

```
warc_record_offset
1630441
6515746
6569005
10552325
19534709
```

Next, we can pass that selection to warc2zip with `--select`, using the same
archive as before:

```sh
warc2zip Warming-2021-11-19.wacz --select subset.csv --output pdfs.zip
```

The output should include:

```text
Selected 5 of 5 row(s)
```

warc2zip creates `pdfs.zip` with the selected PDFs and their metadata, plus
`pdfs_wacz.zip` with the supporting WACZ files. Extract `pdfs.zip` into `pdfs` and
open the generated folder inside it to see the documents.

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
