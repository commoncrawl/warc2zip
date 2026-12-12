# Looking at a few hours of the news crawl with warc2zip

[All tutorials](README.md)

This tutorial explores three consecutive files from the
[Common Crawl News dataset (CC-NEWS)](https://data.commoncrawl.org/crawl-data/CC-NEWS/index.html),
from **November 1, 2025**. We'll use warc2zip to see what was saved, then extract
nine pages to examine their content and language.

```mermaid
flowchart LR
    warcs["Three news WARCs"] --> headers["CSV inventory and headers"]
    headers --> selection["A small content selection"]
    selection --> findings["Understand the saved pages"]
```

This builds on [Work in a Warming World](warming-world.md). You'll need the CLI,
a spreadsheet program or text editor for the CSVs, and a text editor for the
saved HTML.

🦆 Duck notes share findings from [Deeper into the news crawl](deeper-into-news-crawl.md),
which explores the same files with DuckDB in more detail than a spreadsheet allows.

## Task 1: Choose a few hours of the crawl

### Set up warc2zip

If you haven't installed warc2zip yet, the [installation instructions](../README.md#installation)
cover the setup. Keep the Python environment active for the commands below.

Create a folder named `news-tutorial` wherever you like and switch to it in the
same terminal. We'll run all the commands from that folder.

### Choose and download the WARCs

CC-NEWS lists WARC paths by month. Our files come from the
[November 2025 listing](https://data.commoncrawl.org/crawl-data/CC-NEWS/2025/11/warc.paths.gz).
The timestamp in each filename marks its first record. For example,
`20251101004549` means **November 1, 2025, at 00:45:49 UTC**. We'll use three
consecutive files and check their capture dates after extracting the metadata.

Download these three files into `news-tutorial`, keeping their original names:

| Label used below | WARC download |
| --- | --- |
| news-1 | [CC-NEWS-20251101004549-04954.warc.gz](https://data.commoncrawl.org/crawl-data/CC-NEWS/2025/11/CC-NEWS-20251101004549-04954.warc.gz) |
| news-2 | [CC-NEWS-20251101021758-04955.warc.gz](https://data.commoncrawl.org/crawl-data/CC-NEWS/2025/11/CC-NEWS-20251101021758-04955.warc.gz) |
| news-3 | [CC-NEWS-20251101033728-04956.warc.gz](https://data.commoncrawl.org/crawl-data/CC-NEWS/2025/11/CC-NEWS-20251101033728-04956.warc.gz) |

The downloads total about **3.2 GB**, plus space for the outputs. Leave the WARCs
compressed. We'll use news-1, news-2, and news-3 as short labels for the files.

> [!TIP]
> warc2zip also accepts WARC URLs, but we'll read these files twice: first for
> metadata, then for selected content. Local copies avoid a second download.

### Extract the metadata

Let's get an overview of the responses before opening individual pages.
`--metadata-only` writes the inventory and headers without saving page content:

```sh
warc2zip CC-NEWS-20251101004549-04954.warc.gz --metadata-only --output news-1-metadata.zip
warc2zip CC-NEWS-20251101021758-04955.warc.gz --metadata-only --output news-2-metadata.zip
warc2zip CC-NEWS-20251101033728-04956.warc.gz --metadata-only --output news-3-metadata.zip
```

Extract each ZIP into its own folder, named `news-1-metadata`,
`news-2-metadata`, or `news-3-metadata`. Inside each is a generated folder whose
name varies between runs. The tables we'll use are:

| File | What we can learn from it |
| --- | --- |
| `manifest.csv` | Capture URL, date, HTTP status, content type, size, and position in the WARC. |
| `response_http_headers.csv` | Server headers, including the reported content language and content type. |

Use `filename` to match a capture's inventory row to its header rows. Keep the
three WARCs separate when comparing files: numbering starts again in each WARC.

## Task 2: Start with the headers

### When were the responses captured?

Open the three `manifest.csv` files and compare the earliest and latest values
in `warc_date`. They cover roughly **four and a half hours** on November 1, 2025.
This tells us the capture period, not when the articles were published.

### Which responses were saved?

Do the files include redirects and errors, or only successful replies? Count
`http_status_code` in each manifest to find out:

| Saved HTTP status | news-1 | news-2 | news-3 | Total |
| --- | ---: | ---: | ---: | ---: |
| 200: successful response | 15,061 | 15,532 | 15,612 | 46,205 |
| 3xx redirects | 0 | 0 | 0 | 0 |
| 403: forbidden | 0 | 0 | 0 | 0 |
| 429: too many requests | 0 | 0 | 0 | 0 |
| 503: service unavailable | 0 | 0 | 0 | 0 |
| Other statuses | 0 | 0 | 0 | 0 |

All **46,205 responses** have HTTP `200`. The CC-NEWS files in this window
contain only successful HTTP responses, with no saved redirects or errors.

> 🦆 A `200` can still hide a block: in a November 2026 file,
> [0.8% of responses are bot challenges](deeper-into-news-crawl.md#blocked-sites-saved-as-200).

### What kinds of content were saved?

To see which formats we'll be working with, count `detected_mime_type` in the
manifests and add the counts from the three files:

| Content type | Captures |
| --- | ---: |
| `text/html` | 46,081 |
| `application/octet-stream` | 123 |
| `application/pdf` | 1 |
| **Total** | **46,205** |

Almost all captures are HTML, so we'll focus on HTML pages. The 123 generic
`application/octet-stream` entries have empty `content_type_header` values.
warc2zip uses that fallback when no Content-Type header was stored.

> 🦆 All 123 come from [kp.ru and its regional sites](deeper-into-news-crawl.md#where-do-the-responses-without-a-content-type-come-from).

URLs can also identify technical files. A path of `/robots.txt` in
`warc_target_uri` would identify a site's crawling rules. No such URL appears
in these manifests.

> 🦆 [Ten hosts supply 44% of all responses](deeper-into-news-crawl.md#which-sites-dominate), and
> not all are news: salary tables, crypto prices, and fundraising pages are
> among them.

### What can the headers tell us about language?

We can start with the server's
[Content-Language declaration](https://www.rfc-editor.org/rfc/rfc9110.html#section-8.5).
In `response_http_headers.csv`, find rows where `header_name` is
`content_language`. The language code is in `header_value`, such as `en` for
English.

For each WARC, compare the matching filenames with that WARC's `manifest.csv`.
A manifest filename without a matching language-header row has no declaration.
Count each filename once within its WARC, then add the counts across the files.
Only **983 of 46,205 responses**, about **2.1%**, have this header.

Group English variants such as `en`, `en-US`, and `en-gb, en` together, ignoring
capitalization. Keep `und`, meaning undetermined, in its own group:

| Declaration | Responses |
| --- | ---: |
| English, including regional variants | 348 |
| Other named languages | 633 |
| Undetermined, reported as `und` | 2 |
| No Content-Language header | 45,222 |
| **Total** | **46,205** |

Most captures have no language declaration, so these headers give us only a
partial picture. Next, we'll compare some declarations with the saved text.

> 🦆 [Every request asks for English first](deeper-into-news-crawl.md#task-3-see-what-ccbot-asked-for),
> but only 36 responses say they vary by that header.

## Task 3: Look at a small content selection

### Choose the captures

We'll choose examples with little stored content and with different language
headers. In the manifests, look for `text/html` in `detected_mime_type` and compare
`payload_size`. Use the filenames from the language-header rows to find their
corresponding manifest rows.

The nine examples below let us check whether a successful reply contains news
text and whether its language header agrees with that text.

Each selection CSV lists `warc_record_offset` values from one WARC's manifest.
For example, news-1's `1001649.html` has just 212 content bytes and the offset
`106823771`. Copying that offset into the selection identifies the capture.

Save this as `news-1-subset.csv` in `news-tutorial`:

```csv
warc_record_offset
889533
1667163
6966748
106823771
```

Save this as `news-2-subset.csv`:

```csv
warc_record_offset
56172184
98383853
117655048
```

Save this as `news-3-subset.csv`:

```csv
warc_record_offset
1027027
50089329
```

### Extract the selected content

Now we can ask warc2zip to save only those captures:

```sh
warc2zip CC-NEWS-20251101004549-04954.warc.gz --select news-1-subset.csv --output news-1-content.zip
warc2zip CC-NEWS-20251101021758-04955.warc.gz --select news-2-subset.csv --output news-2-content.zip
warc2zip CC-NEWS-20251101033728-04956.warc.gz --select news-3-subset.csv --output news-3-content.zip
```

The commands select **4**, **3**, and **2** captures from news-1, news-2, and
news-3. Each output contains the selected content and its metadata, with the
original filenames.

Extract the three content ZIPs into separate folders. Read the saved HTML in a
text editor to examine what was captured. The `charset` in `content_type_header`
can tell you the encoding to use. For news-3's `1000016.html`, it is `euc-jp`.

## Task 4: See what the pages contain

### Pages without the expected article text

Let's start with the small HTML responses. Their size made them worth checking,
but reading the saved HTML tells us what was actually returned:

| Input | Filename | Stored content bytes | What is in the saved HTML? |
| --- | --- | ---: | --- |
| news-1 | `1001649.html` | 212 | Daily Herald: a script referencing `_Incapsula_Resource`, with no article text. |
| news-1 | `1000129.html` | 1,064 | SportSpyder: a title, JavaScript references, and an empty application container. No article text. |

Both replies have HTTP `200`, but neither contains article text. This shows why
we need to read selected content as well as count successful responses.

CNA's `1001803.html` in news-2 and The Independent's `1000798.html` in news-3
contain article text alongside sign-in or support prompts. We found no
login-wall example in the nine selected pages.

> 🦆 Of the 3,424 HTML replies under 30 KB,
> [3,059 have almost no readable text](deeper-into-news-crawl.md#count-the-pages-without-text). Most
> are pages that need JavaScript; only 3 are bot challenges.

### Language in the saved text

Compare the text with its HTTP `content_language` value and, where present,
the `lang` attribute on the HTML's `<html>` tag:

| Input | Filename | Saved content |
| --- | --- | --- |
| news-1 | `1000017.html` | Portuguese text on TVI. The HTTP language declaration is `en`, while the HTML declares `pt`. |
| news-1 | `1000030.html` | Greek text on SDNA, with `el` in both declarations. |
| news-2 | `1000866.html` | Arabic text on Alaraby, with an `ar` declaration. |
| news-2 | `1001499.html` | Spanish text on Antena 2, with an `es` declaration. |
| news-2 | `1001803.html` | English text on CNA. |
| news-3 | `1000016.html` | Japanese text on Livedoor. The HTTP language declaration is missing, while the HTML declares `ja`. |
| news-3 | `1000798.html` | English text on The Independent. |

The Daily Herald and SportSpyder captures have no article text to classify.
Of the seven captures with news text, five are non-English. We chose these
examples partly for their languages, so this ratio does not estimate the
language mix of all three WARCs.

> 🦆 In a random sample of 1,000 pages, [`<html lang>` is on 98% and agrees with
> the detected language 97% of the time](deeper-into-news-crawl.md#compare-declarations-with-the-text).
> [About two thirds aren't in English](deeper-into-news-crawl.md#estimate-the-language-mix).

### Page size and article length

The Livedoor capture, news-3's `1000016.html`, contains a short summary linking
to the full article. Yet its `payload_size` is about 250 KB because the saved
HTML also contains navigation and other page material. That column measures
response bytes, not article length.

## What can we learn from this?

These CC-NEWS files contain mostly HTML, all returned with HTTP 200. The selected
pages include news text, a summary page, and HTML without article text.

The examples also show several languages and a Portuguese page with an English
language header. Most responses have no language declaration at all.

With warc2zip, we can use CSVs to describe the larger collection, then extract
particular captures to understand what those descriptions mean.

Further information: [CC-NEWS dataset](https://data.commoncrawl.org/crawl-data/CC-NEWS/index.html),
[news crawler](https://github.com/commoncrawl/news-crawl), and
[warc2zip options](../README.md#options).
