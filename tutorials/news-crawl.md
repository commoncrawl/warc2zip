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
saved HTML. To count across files, we'll add DuckDB, and later a short Python
script.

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
| `request_http_headers.csv` | The headers CCBot sent for each capture, such as its user agent. |

Use `filename` to match a capture's inventory row to its header rows. Keep the
three WARCs separate when comparing files: numbering starts again in each WARC.

### Load the tables into DuckDB

A spreadsheet handles one CSV at a time. To count across all three files, we'll
also use [DuckDB](https://duckdb.org/), which runs SQL on CSVs. Install it in
the same Python environment:

```sh
pip install duckdb-cli
```

Save this as `setup.sql`. It loads every `*-metadata` folder, adds an `input`
column with the label (`news-1`, …), and adds each capture's `host`. The header
tables contain quoted ETag values, so we tell DuckDB how quotes are escaped:

```sql
CREATE OR REPLACE TABLE manifest AS
SELECT regexp_extract(source, '^([^/]+)-metadata', 1) AS input,
       regexp_extract(warc_target_uri, '://([^/:?#]+)', 1) AS host, *
FROM read_csv('*-metadata/*/manifest.csv', filename = 'source');

CREATE OR REPLACE TABLE response_headers AS
SELECT regexp_extract(source, '^([^/]+)-metadata', 1) AS input, *
FROM read_csv('*-metadata/*/response_http_headers.csv', filename = 'source', quote = '"', escape = '"');

CREATE OR REPLACE TABLE request_headers AS
SELECT regexp_extract(source, '^([^/]+)-metadata', 1) AS input, *
FROM read_csv('*-metadata/*/request_http_headers.csv', filename = 'source', quote = '"', escape = '"');
```

Load it into a database file, then open DuckDB to run the queries below:

```sh
duckdb news.duckdb < setup.sql
duckdb news.duckdb
```

> [!TIP]
> Keep DuckDB open in this terminal. Run the `warc2zip` and `python` commands
> in a second terminal, in `news-tutorial`, with the Python environment active.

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
contain only successful HTTP responses, with no saved redirects or errors. That
isn't special to this window: CC-NEWS saves only successful replies. Keep in mind
that a `200` tells us the server answered, not what it sent. Task 4 shows why
that matters.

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
warc2zip uses that fallback when no Content-Type header was stored. Which sites
sent them?

```sql
SELECT host, count(*) AS responses FROM manifest
WHERE detected_mime_type = 'application/octet-stream'
GROUP BY host ORDER BY responses DESC;
```

All 123 come from kp.ru and 17 of its regional sites, such as `www.hab.kp.ru`.

URLs can also identify technical files. A path of `/robots.txt` in
`warc_target_uri` would identify a site's crawling rules. No such URL appears
in these manifests.

### Which sites dominate?

Count the hosts across the three manifests, with each host's share of all
responses:

```sql
SELECT host, count(*) AS responses,
       round(100 * count(*) / (SELECT count(*) FROM manifest), 1) AS percent
FROM manifest GROUP BY host ORDER BY responses DESC LIMIT 10;
```

Together, these ten hosts supply **44%** of all responses, and many are
debatably not news. Opening a few URLs from each shows what they are (we
combined the three mexc hosts):

| Host | Responses | What the URLs show |
| --- | ---: | --- |
| www.mexc.fm, www.mexc.co, www.mexc.com | 5,605 | Crypto prices |
| boxofficebuz.com | 2,611 | Movie credits |
| www.levels.fyi | 2,475 | Salary tables |
| tw.news.yahoo.com | 2,287 | News |
| www.xe.com | 2,153 | SWIFT codes |
| news.livedoor.com | 1,943 | News |
| www.zeffy.com | 1,614 | Fundraising pages |
| hackernoon.com | 1,490 | Tech articles |

CC-NEWS follows the feeds and sitemaps of the sites it crawls, so "news" is
broad here: movie pages, exchange rates, and crypto prices change often, while
salary tables and donation forms are a stretch. If you need a narrower
definition, filter by host.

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
partial picture.

### What did CCBot ask for?

warc2zip links each response to the request that fetched it. Count the
`user_agent` and `accept_language` values in the request headers:

```sql
SELECT header_name, header_value, count(*) AS requests
FROM request_headers WHERE header_name IN ('user_agent', 'accept_language')
GROUP BY ALL ORDER BY header_name DESC;
```

| Request header | Value | Requests |
| --- | --- | ---: |
| `user_agent` | `CCBot/3.0 (https://commoncrawl.org/faq/; info@commoncrawl.org)` | 46,205 |
| `accept_language` | `en-us,en-gb,en;q=0.7,*;q=0.3` | 46,205 |

Every request asks for English first and accepts other languages with a lower
weight (`q=0.3`). Could that make sites send us English pages? Only if a site
picks the language from this header, and such sites should say so with
`Vary: Accept-Language` in their response headers:

```sql
SELECT count(*) AS responses FROM response_headers
WHERE header_name = 'vary' AND header_value ILIKE '%accept-language%';
```

Only **36 responses** (0.08%) do. Most sites choose the language by URL
instead. For example, count the different first path segments of the
levels.fyi URLs:

```sql
SELECT count(DISTINCT split_part(warc_target_uri, '/', 4)) AS first_path_segments,
       count(*) AS responses
FROM manifest WHERE host = 'www.levels.fyi';
```

Of the 46, 45 are locale paths, such as `/de-de/` and `/es-419/`. The other is
`/companies/`, the default English path.

Next, we'll compare some language declarations with the saved text.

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

### How common are replies without article text?

Two examples don't tell us how often this happens, so let's look at every
small reply. In DuckDB, save the `text/html` captures with a `payload_size`
under 30,000 as one selection CSV per WARC:

```sql
COPY (SELECT warc_record_offset FROM manifest WHERE input = 'news-1'
      AND detected_mime_type = 'text/html' AND payload_size < 30000) TO 'news-1-small.csv';
COPY (SELECT warc_record_offset FROM manifest WHERE input = 'news-2'
      AND detected_mime_type = 'text/html' AND payload_size < 30000) TO 'news-2-small.csv';
COPY (SELECT warc_record_offset FROM manifest WHERE input = 'news-3'
      AND detected_mime_type = 'text/html' AND payload_size < 30000) TO 'news-3-small.csv';
```

In your second terminal, extract them as in Task 3:

```sh
warc2zip CC-NEWS-20251101004549-04954.warc.gz --select news-1-small.csv --output news-1-small.zip
warc2zip CC-NEWS-20251101021758-04955.warc.gz --select news-2-small.csv --output news-2-small.zip
warc2zip CC-NEWS-20251101033728-04956.warc.gz --select news-3-small.csv --output news-3-small.zip
```

That's **3,424** pages, too many to read one by one. A short Python script can
pull the readable text out of each page with
[trafilatura](https://trafilatura.readthedocs.io/), detect its language with
[fastText lid.176](https://fasttext.cc/docs/en/language-identification.html),
and look for the signatures of common bot challenges. Install the two libraries
and download the language model (131 MB):

```sh
pip install trafilatura fasttext-predict
curl -O https://dl.fbaipublicfiles.com/fasttext/supervised-models/lid.176.bin
```

Save this as `page_text.py`:

```python
"""Describe the HTML pages in warc2zip content ZIPs.
Usage: python page_text.py OUTPUT.csv CONTENT.zip ..."""
import csv, io, re, sys, zipfile
import fasttext, trafilatura

model = fasttext.load_model("lid.176.bin")
HTML_LANG = re.compile(rb"<html[^>]*\blang\s*=\s*[\"']?([A-Za-z]{2,3})", re.I)
CHARSET = re.compile(r"charset=[\"']?([\w.:-]+)", re.I)
CHALLENGE = re.compile(
    rb"_Incapsula_Resource|Just a moment\.\.\.|Attention Required|Pardon Our Interruption"
    rb"|Challenge Validation|slowAES|error-section--waiting|<title>Access Denied"
    rb"|<title>Bot Verification|enable JavaScript and cookies to continue"
    rb"|Please enable cookies in your browser|" + "Проверка безопасности".encode(), re.I)

out = csv.writer(open(sys.argv[1], "w", newline="", encoding="utf-8"))
out.writerow(["warc_filename", "warc_record_offset", "html_lang", "text_chars",
              "language", "confidence", "challenge"])
for path in sys.argv[2:]:
    with zipfile.ZipFile(path) as z:
        folder = z.namelist()[0].split("/")[0]
        for row in csv.DictReader(io.TextIOWrapper(z.open(f"{folder}/manifest.csv"), "utf-8")):
            html = z.read(f"{folder}/{row['filename']}")
            # Decode with the charset the server declared; otherwise trafilatura guesses.
            charset = CHARSET.search(row["content_type_header"] or "")
            try:
                page = html.decode(charset.group(1), "replace") if charset else html
            except LookupError:
                page = html
            text = " ".join((trafilatura.extract(page, favor_recall=True) or "").split())
            language, confidence = "", 0.0
            if text:
                (label,), (p,) = model.predict(text[:3000])
                language, confidence = label.removeprefix("__label__"), round(float(p), 3)
            lang = HTML_LANG.search(html[:5000])
            challenge = CHALLENGE.search(html)
            out.writerow([row["warc_filename"], row["warc_record_offset"],
                          lang.group(1).decode().lower() if lang else "", len(text),
                          language, confidence,
                          challenge.group(0).decode("utf-8", "replace") if challenge else ""])
```

Run it on the three ZIPs:

```sh
python page_text.py small-pages.csv news-?-small.zip
```

Back in DuckDB, load the results and join them to the manifest:

```sql
CREATE OR REPLACE TABLE small_text AS FROM read_csv('small-pages.csv');
CREATE OR REPLACE TABLE small AS
SELECT * FROM small_text JOIN manifest USING (warc_filename, warc_record_offset);
```

How many are bot challenges, and how many have less than 200 characters of
readable text?

```sql
SELECT count(*) AS small_html, count(challenge) AS bot_challenges,
       count(*) FILTER (challenge IS NULL AND text_chars < 200) AS without_text
FROM small;
```

**3,059** of the 3,424 have almost no text. Which hosts sent them?

```sql
SELECT host, count(*) AS pages FROM small
WHERE challenge IS NULL AND text_chars < 200
GROUP BY host ORDER BY pages DESC LIMIT 8;
```

We opened a few pages from the largest groups in a text editor:

| Host | Pages without text | What the saved HTML contains |
| --- | ---: | --- |
| boxofficebuz.com | 2,611 | An application shell: a title, scripts, and an empty container. |
| sportspyder.com | 204 | The same kind of shell as our news-1 example. |
| www.beritaharian.sg | 69 | Broken URLs that contain an encoded `<a href="`. |
| ww25.yjc.news, ww25.telecomsignaling.com | 69 | Parked domains. |

Finally, the bot challenges:

```sql
SELECT host, challenge, count(*) AS pages FROM small
WHERE challenge IS NOT NULL GROUP BY ALL ORDER BY pages DESC;
```

Only **3** are bot challenges: the two Daily Herald pages and one cmhheli.com
page, all with `_Incapsula_Resource`. Most pages without text are simply pages
that need JavaScript to show anything.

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

To estimate it, let's take 1,000 random HTML captures and compare their
declarations with the language our script detects in the main text. Sorting by
a hash of the record ID gives a random sample that's the same every time. In
DuckDB:

```sql
CREATE OR REPLACE TABLE sample AS
SELECT input, warc_record_offset FROM manifest
WHERE detected_mime_type = 'text/html' ORDER BY md5(warc_record_id) LIMIT 1000;
COPY (SELECT warc_record_offset FROM sample WHERE input = 'news-1') TO 'news-1-sample.csv';
COPY (SELECT warc_record_offset FROM sample WHERE input = 'news-2') TO 'news-2-sample.csv';
COPY (SELECT warc_record_offset FROM sample WHERE input = 'news-3') TO 'news-3-sample.csv';
```

In your second terminal, extract the sample and run the script again:

```sh
warc2zip CC-NEWS-20251101004549-04954.warc.gz --select news-1-sample.csv --output news-1-sample.zip
warc2zip CC-NEWS-20251101021758-04955.warc.gz --select news-2-sample.csv --output news-2-sample.zip
warc2zip CC-NEWS-20251101033728-04956.warc.gz --select news-3-sample.csv --output news-3-sample.zip
python page_text.py sample-pages.csv news-?-sample.zip
```

In DuckDB, take each response's HTTP language declaration, reduced to its first
two letters (`en-US` becomes `en`), and join it to the script's results:

```sql
CREATE OR REPLACE TABLE languages AS
SELECT input, filename, lower(left(trim(first(header_value)), 2)) AS content_language
FROM response_headers WHERE header_name = 'content_language' GROUP BY ALL;
CREATE OR REPLACE TABLE sample_text AS FROM read_csv('sample-pages.csv');
CREATE OR REPLACE TABLE pages AS
SELECT * FROM sample_text
JOIN manifest USING (warc_filename, warc_record_offset)
LEFT JOIN languages USING (input, filename);
```

How often is each declaration present, and how often does it agree with the
detected language?

```sql
SELECT 'HTTP content_language' AS declaration,
       round(100 * count(content_language) / count(*), 1) AS present_pct,
       round(100 * avg((content_language = language)::int), 1) AS agrees_pct
FROM pages
UNION ALL
SELECT 'HTML lang', round(100 * count(html_lang) / count(*), 1),
       round(100 * avg((html_lang = language)::int), 1)
FROM pages;
```

| Declaration | Present on | Agrees with the detected language |
| --- | ---: | ---: |
| HTTP `content_language` | 2.3% | 87.0% |
| HTML `<html lang>` | 98.2% | 96.6% |

Agreement counts only pages that have both a declaration and detected text: 856
of 886 for `<html lang>`, and 20 of just 23 for the HTTP header, so that rate is
rough. The
`lang` attribute is almost always there and usually right, so it's a cheap way
to estimate the language mix. What share of the pages aren't in English? We
count only confident detections:

```sql
SELECT round(100 * avg((language <> 'en' AND confidence >= 0.5)::int), 1) AS non_english_pct,
       count(*) AS pages FROM pages;
```

**About 68%** aren't. With 1,000 pages, that estimate is good to about 3
points either way. Which languages lead?

```sql
SELECT coalesce(language, '(no text)') AS language, count(*) AS pages
FROM pages GROUP BY ALL ORDER BY pages DESC, language LIMIT 8;
```

After English (219 pages), Spanish, French, Chinese, and Turkish lead, then
Bulgarian and Japanese, tied at 43. 96
sampled pages have no text to classify.

### Page size and article length

The Livedoor capture, news-3's `1000016.html`, contains a short summary linking
to the full article. Yet its `payload_size` is about 250 KB because the saved
HTML also contains navigation and other page material. That column measures
response bytes, not article length.

## Other months look different

These three files cover only a few hours. Two files from other years show things
we didn't see here. To try them, create a folder named `news-other`, copy
`setup.sql`, `page_text.py`, and `lid.176.bin` into it, and download:

| Label used below | WARC download |
| --- | --- |
| 2022 | [CC-NEWS-20220530033208-01446.warc.gz](https://data.commoncrawl.org/crawl-data/CC-NEWS/2022/05/CC-NEWS-20220530033208-01446.warc.gz) |
| 2026 | [CC-NEWS-20261124132351-00062.warc.gz](https://data.commoncrawl.org/crawl-data/CC-NEWS/2026/11/CC-NEWS-20261124132351-00062.warc.gz) |

Extract the metadata as in Task 1:

```sh
warc2zip CC-NEWS-20220530033208-01446.warc.gz --metadata-only --output 2022-metadata.zip
warc2zip CC-NEWS-20261124132351-00062.warc.gz --metadata-only --output 2026-metadata.zip
```

Extract the ZIPs into folders named `2022-metadata` and `2026-metadata`. Quit
any DuckDB session still open in `news-tutorial`, then load the new files from
`news-other`:

```sh
duckdb news.duckdb < setup.sql
duckdb news.duckdb
```

### A new crawler

`warcinfo.csv` describes the crawler that wrote each WARC:

```sql
SELECT regexp_extract(source, '^([^/]+)-metadata', 1) AS input, header_name, header_value
FROM read_csv('*-metadata/*/warcinfo.csv', filename = 'source')
WHERE header_name IN ('_body.software', '_body.http_header_user_agent') ORDER BY ALL;
```

The 2022 file was written by StormCrawler 1.17 as `CCBot/3.0`, the 2026 file
by StormCrawler 3.7.0 as `CCBot/2.0`. The switch happened in August 2026.

### Walls under their own URL

Sometimes a site redirects the crawler to a bot check or consent page, and the
crawler saves that page under its own address:

```sql
SELECT input, host, count(*) AS responses,
       count(*) FILTER (warc_target_uri LIKE '%/tosv2.html%'
                        OR warc_target_uri LIKE '%/zustimmung%') AS walls
FROM manifest WHERE host IN ('www.bloomberg.com', 'www.zeit.de')
GROUP BY ALL ORDER BY ALL;
```

In 2022, 23 of 24 bloomberg.com captures are `tosv2.html`, a bot check, and all
21 zeit.de captures are `zustimmung`, a consent page.

### Pages written for bots

```sql
SELECT input, host, count(*) AS responses FROM manifest
WHERE detected_mime_type = 'text/markdown' GROUP BY ALL;
```

In 2026, time.com sent CCBot 7 Markdown "agent pages" instead of HTML.

### Blocked sites saved as `200`

Repeat the small-reply steps from Task 4 for the 2026 file. In DuckDB:

```sql
COPY (SELECT warc_record_offset FROM manifest WHERE input = '2026'
      AND detected_mime_type = 'text/html' AND payload_size < 30000) TO '2026-small.csv';
```

In your second terminal, in `news-other`:

```sh
warc2zip CC-NEWS-20261124132351-00062.warc.gz --select 2026-small.csv --output 2026-small.zip
python page_text.py small-pages.csv 2026-small.zip
```

Back in DuckDB, load the results and count the challenges among all of the
file's responses:

```sql
CREATE OR REPLACE TABLE small_text AS FROM read_csv('small-pages.csv');
SELECT count(*) AS responses, count(challenge) AS bot_challenges,
       round(100 * count(challenge) / count(*), 1) AS pct
FROM manifest LEFT JOIN small_text USING (warc_filename, warc_record_offset)
WHERE input = '2026';
```

Then count them per host, next to each host's total responses:

```sql
SELECT host, count(challenge) AS bot_challenges, count(*) AS responses
FROM manifest LEFT JOIN small_text USING (warc_filename, warc_record_offset)
WHERE input = '2026' GROUP BY host HAVING bot_challenges > 0
ORDER BY bot_challenges DESC LIMIT 6;
```

163 of the file's 20,191 responses (0.8%) are bot challenges. Every capture
from 05.ru (136), www.irna.ir (14), and www.soccer.ru (7) is one.

## What can we learn from this?

These CC-NEWS files contain mostly HTML, all returned with HTTP 200. The selected
pages include news text, a summary page, and HTML without article text. Across
all small replies, most pages without text are JavaScript shells, and a handful
of sites, not all of them clearly news, supply a large share of all responses.

The examples also show several languages and a Portuguese page with an English
language header. Most responses have no HTTP language declaration, but almost
all pages declare one in `<html lang>`, and about two thirds aren't in English.

With warc2zip, we can use CSVs to describe the larger collection, then extract
particular captures to understand what those descriptions mean.

Further information: [CC-NEWS dataset](https://data.commoncrawl.org/crawl-data/CC-NEWS/index.html),
[news crawler](https://github.com/commoncrawl/news-crawl), and
[warc2zip options](../README.md#options).
