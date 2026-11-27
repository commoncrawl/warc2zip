# Exploring Work in a Warming World with warc2zip

[All tutorials](README.md)

[warc2zip](../README.md) turns web archives into ordinary content files and CSV
metadata. We'll use it to explore York University's
[Work in a Warming World (W3) website archive](https://yorkspace.library.yorku.ca/items/957eb908-4e4b-43aa-a667-65220f50e6c0),
captured on **November 19, 2021**, and about **78 MB** in size.

We'll learn how to install warc2zip, examine captures through their metadata,
and save five PDFs about work and climate change.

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

## Task 1: Prepare the files

Choose one setup guide. Each guide covers its own installation and conversion steps,
then brings you back here for the shared analysis.

| Setup guide | Installation | Conversion |
| --- | --- | --- |
| [Python CLI](warming-world-python-cli.md) | Python package | Metadata first, selected content later. |
| [Standalone CLI](warming-world-standalone-cli.md) | Executable, no Python required | Metadata first, selected content later. |
| [Desktop app](warming-world-standalone-gui.md) | App, no Python required | All content and metadata at once. |

After preparation, `warming-tutorial` should contain the original archive and a
copy of `manifest.csv`. Keep the other CSV files in the folder produced by your
conversion. You will use these files below:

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

Before treating each inventory row as a separate document, let's see what kinds
of captures the archive contains. A spreadsheet program can count how often
each value in `warc_type` occurs. For our example, the counts are:

| Capture type | Count |
| --- | ---: |
| response | 1,139 |
| revisit | 3,980 |
| **Total** | **5,119** |

Most captures are revisits. A **response** stores the server's reply, including
headers and any returned content. A **revisit** records another capture of
previously stored content. Its `.revisit` filename identifies the capture, but
adds no content file. We therefore cannot treat every row as another document.

To find documents among the website's images, scripts, and other files, we can
count the values in `detected_mime_type`, with one count for each manifest row.
Here are some of the content types in the inventory:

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

Let's follow `1000403.pdf` from the inventory into the header tables.
warc2zip assigned that filename, and we'll save the PDF itself later.
In `response_http_headers.csv`, the row with that `filename` and `content_type`
as its `header_name` looks like this:

| filename | header_name | header_value |
| --- | --- | --- |
| `1000403.pdf` | `content_type` | `application/pdf` |

The server labeled this reply as a PDF. Looking up `1000403.pdf` in
`manifest.csv` connects that reply to the document's original URL.

Look up `1000403.pdf` in `request_http_headers.csv` as well. Its `request_target`
row gives the path requested on the original website. The shared filename links
the request, reply, and PDF:

```mermaid
flowchart TD
    capture["Capture: 1000403.pdf"] --> inventory["manifest.csv: original URL"]
    capture --> request["Request headers: what was requested"]
    capture --> response["Response headers: how the server replied"]
```

## Task 3: Choose the documents

Let's choose PDF captures with successful replies, indicated by HTTP `200`.
In `manifest.csv`, find rows where `detected_mime_type` is `application/pdf`
and `http_status_code` is `200`
on the same row. This gives **13 PDF captures**.

To see how many store a PDF, compare `warc_type` and `payload_size`. These two
captures of the English conference booklet illustrate the difference:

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

To find the earlier capture, we can look at `warc_refers_to_target_uri` and
`warc_refers_to_date` on the `1000590.revisit` row in `manifest.csv`. Their values
match the URL and capture date of `1000589.pdf`. That connects the zero-byte
revisit to the capture that stores the PDF.

We can now turn that distinction into our selection. We want successful PDF
responses that store the content, so the selected rows need all three values:

| Column | Value | Meaning |
| --- | --- | --- |
| `detected_mime_type` | `application/pdf` | PDF captures |
| `http_status_code` | `200` | Successful responses |
| `warc_type` | `response` | Captures that store the PDF body |

**Five rows** have all three values. The other eight are revisits. We'll use the
five response rows to save the documents.

## Task 4: Save the selected documents

> [!NOTE]
> The CSV selection and command below require either CLI version. The desktop app
> cannot read `subset.csv`. If you used the app, the content is already converted.
> Copy the five selected files from the generated folder inside `converted` into
> `selected-pdfs`, keeping their original filenames. Then continue with
> [Check the saved PDFs](#check-the-saved-pdfs).

### Extract a CLI selection

The `warc_record_offset` column identifies each capture's position in its WARC.
All `source_uri` values here name `archive/data.warc.gz` inside the WACZ, so
those offsets are enough to identify our five captures.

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

Next, we can pass `subset.csv` to warc2zip with `--select`, using the original
WACZ as input:

```sh
warc2zip Warming-2021-11-19.wacz --select subset.csv --output pdfs.zip
```

For the standalone executable, use `warc2zip.exe` on Windows or `./warc2zip` on
macOS and Linux in place of `warc2zip`. The input file and options are the same
for both CLI versions.

The output should include:

```text
Selected 5 of 5 row(s)
```

This confirms that warc2zip found all five captures from our selection.

warc2zip creates `pdfs.zip` with the selected PDFs and their metadata, plus
`pdfs_wacz.zip` with the supporting WACZ files. Extract `pdfs.zip` into `pdfs` and
open the generated folder inside `pdfs` to see the documents.

### Check the saved PDFs

The `payload_size` values for our five selected rows add up to about **7 MB**.
The saved PDFs keep their filenames from the original manifest. Opening the PDFs
in a PDF reader gives us the page counts below:

| Filename | Document | PDF pages |
| --- | --- | ---: |
| `1000403.pdf` | Conference speaker biography | 3 |
| `1000587.pdf` | Summary of a 2013 conference presentation | 1 |
| `1000589.pdf` | English program and abstracts for the 2013 W3 conference | 43 |
| `1000641.pdf` | French program and abstracts for the same conference | 55 |
| `1003024.pdf` | *What Do We Know? What Do We Need to Know?*, a research review on work and climate change in Canada | 279 |

The `manifest.csv` inside `pdfs.zip` links the saved files to their original URLs
and record IDs.

## The documents in context

The collection includes a research review, conference programs, and supporting material.
Together, they offer several ways to explore how work and climate change were discussed at the time.

The research review's cover dates it to **December 2010**, the conference took place in **2013**,
and the website capture is from **2021**. The archive preserves several layers of time in the same collection.

Further information: [warc2zip README](../README.md) and
[Introducing warc2zip](https://commoncrawl.org/blog/introducing-warc2zip).
Rights information is available on the
[YorkSpace item page](https://yorkspace.library.yorku.ca/items/957eb908-4e4b-43aa-a667-65220f50e6c0).
