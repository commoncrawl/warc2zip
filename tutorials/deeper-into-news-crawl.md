# Deeper into the news crawl with warc2zip and DuckDB

[All tutorials](README.md)

In [A few hours of the news crawl](news-crawl.md), we counted values in a
spreadsheet and read nine pages closely. That shows what individual captures
look like, but not how common they are. This tutorial asks questions across all
**46,205 responses** in the same three files:

- Which sites supply most of the responses?
- What did the crawler ask for?
- How many replies contain no article text?
- How far can we trust the language that pages declare?

```mermaid
flowchart LR
    metadata["CSV metadata"] --> duckdb["DuckDB queries"]
    duckdb --> selections["Larger selections"]
    selections --> script["Text and language script"]
    script --> duckdb
```

We'll use [DuckDB](https://duckdb.org/), which runs SQL queries on CSV files,
and a short Python script that you can copy. You don't need to know SQL
already: each query comes with a sentence explaining what it does.

## Task 1: Load the metadata into DuckDB

### Start from the news crawl tutorial

The [news crawl tutorial](news-crawl.md) had you create a folder called
`news-tutorial`, where you downloaded the three WARCs and extracted the
`news-1-metadata`, `news-2-metadata`, and `news-3-metadata` folders. This
tutorial assumes you have copied or moved that folder into this
`warc2zip/tutorials` folder. We'll use the metadata folders' `manifest.csv`,
`response_http_headers.csv`, and `request_http_headers.csv`.

### Install DuckDB

Install the DuckDB command line, e.g.:

```sh
pip install duckdb-cli
```

### Load the tables

Open DuckDB with a database file in `news-tutorial`:

```sh
duckdb news-tutorial/news.duckdb
```

We need three tables. First, the inventory from every `*-metadata` folder, with
an `input` column for the label (`news-1`, …) and each capture's `host`:

```sql
CREATE OR REPLACE TABLE manifest AS
SELECT regexp_extract(source, '([^/]+)-metadata/', 1) AS input,
       regexp_extract(warc_target_uri, '://([^/:?#]+)', 1) AS host, *
FROM read_csv('news-tutorial/*-metadata/*/manifest.csv', filename = 'source');
```

Next, the response headers. They contain quoted ETag values, so we tell DuckDB
how quotes are escaped:

```sql
CREATE OR REPLACE TABLE response_headers AS
SELECT regexp_extract(source, '([^/]+)-metadata/', 1) AS input, *
FROM read_csv('news-tutorial/*-metadata/*/response_http_headers.csv', filename = 'source', quote = '"', escape = '"');
```

Then the request headers, in the same way:

```sql
CREATE OR REPLACE TABLE request_headers AS
SELECT regexp_extract(source, '([^/]+)-metadata/', 1) AS input, *
FROM read_csv('news-tutorial/*-metadata/*/request_http_headers.csv', filename = 'source', quote = '"', escape = '"');
```

> [!TIP]
> Keep DuckDB open in this terminal. Run the `warc2zip` and `python` commands
> in a second terminal, in the same folder, with the Python environment active.

As a first check, count the responses in each file:

```sql
SELECT input, count(*) AS responses FROM manifest GROUP BY input ORDER BY input;
```

The counts should match the news crawl tutorial: **15,061**, **15,532**, and
**15,612**.

## Task 2: See who supplied the responses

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
salary tables and fundraising pages are a stretch. If you need a narrower
definition, filter by host.

### Where do the responses without a content type come from?

The news crawl tutorial found 123 `application/octet-stream` captures with no
Content-Type header. Which sites sent them?

```sql
SELECT host, count(*) AS responses FROM manifest
WHERE detected_mime_type = 'application/octet-stream'
GROUP BY host ORDER BY responses DESC;
```

All 123 come from kp.ru and 17 of its regional sites, such as `www.hab.kp.ru`.

## Task 3: See what CCBot asked for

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

## Task 4: Count the replies without article text

### Select every small reply

The news crawl tutorial found two small `200` replies without article text. How
often does this happen? In DuckDB, save the `text/html` captures with a
`payload_size` under 30,000 as one selection CSV per WARC:

```sql
COPY (SELECT warc_record_offset FROM manifest WHERE input = 'news-1'
      AND detected_mime_type = 'text/html' AND payload_size < 30000) TO 'news-tutorial/news-1-small.csv';
COPY (SELECT warc_record_offset FROM manifest WHERE input = 'news-2'
      AND detected_mime_type = 'text/html' AND payload_size < 30000) TO 'news-tutorial/news-2-small.csv';
COPY (SELECT warc_record_offset FROM manifest WHERE input = 'news-3'
      AND detected_mime_type = 'text/html' AND payload_size < 30000) TO 'news-tutorial/news-3-small.csv';
```

In your second terminal, extract them as in the news crawl tutorial's Task 3:

```sh
warc2zip news-tutorial/CC-NEWS-20251101004549-04954.warc.gz --select news-tutorial/news-1-small.csv --output news-tutorial/news-1-small.zip
warc2zip news-tutorial/CC-NEWS-20251101021758-04955.warc.gz --select news-tutorial/news-2-small.csv --output news-tutorial/news-2-small.zip
warc2zip news-tutorial/CC-NEWS-20251101033728-04956.warc.gz --select news-tutorial/news-3-small.csv --output news-tutorial/news-3-small.zip
```

### Describe the pages with a script

That's **3,424** pages, too many to read one by one. A short Python script can
pull the readable text out of each page with
[trafilatura](https://trafilatura.readthedocs.io/), detect its language with
[fastText lid.176](https://fasttext.cc/docs/en/language-identification.html),
and look for the signatures of common bot challenges. Install the two libraries,
e.g.:

```sh
pip install trafilatura fasttext-predict
```

Then download the language model (131 MB):

```sh
curl -O https://dl.fbaipublicfiles.com/fasttext/supervised-models/lid.176.bin
```

For each page, the script
([`news-crawl-duckdb-artifacts/page_text.py`](news-crawl-duckdb-artifacts/page_text.py))
writes one row with the `<html lang>` value, the number of
characters of readable text, the detected language and the detector's
confidence, and any bot-challenge signature it found. Run it on the three ZIPs:

```sh
python ./news-crawl-duckdb-artifacts/page_text.py news-tutorial/small-pages.csv news-tutorial/news-?-small.zip
```

### Count the pages without text

Back in DuckDB, load the results and join them to the manifest:

```sql
CREATE OR REPLACE TABLE small_text AS FROM read_csv('news-tutorial/small-pages.csv');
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
| sportspyder.com | 204 | The same kind of shell as SportSpyder's `1000129.html` in news-1. |
| www.beritaharian.sg | 69 | Broken URLs that contain an encoded `<a href="`. |
| ww25.yjc.news, ww25.telecomsignaling.com | 69 | Parked domains. |

Finally, the bot challenges:

```sql
SELECT host, challenge, count(*) AS pages FROM small
WHERE challenge IS NOT NULL GROUP BY ALL ORDER BY pages DESC;
```

Only **3** are bot challenges: the two Daily Herald pages and one cmhheli.com
page, all with `_Incapsula_Resource`. Most pages without text are simply pages
that need JavaScript to show anything. A `200` tells us the server answered, not
that we got the article.

## Task 5: Check the declared languages

### Select a random sample

The news crawl tutorial chose its examples partly for their languages, so they
can't tell us the language mix. To estimate it, let's take 1,000 random HTML
captures and compare their declarations with the language our script detects
in the main text. Sorting by a hash of the record ID gives a random sample
that's the same every time. In DuckDB:

```sql
CREATE OR REPLACE TABLE sample AS
SELECT input, warc_record_offset FROM manifest
WHERE detected_mime_type = 'text/html' ORDER BY md5(warc_record_id) LIMIT 1000;
COPY (SELECT warc_record_offset FROM sample WHERE input = 'news-1') TO 'news-tutorial/news-1-sample.csv';
COPY (SELECT warc_record_offset FROM sample WHERE input = 'news-2') TO 'news-tutorial/news-2-sample.csv';
COPY (SELECT warc_record_offset FROM sample WHERE input = 'news-3') TO 'news-tutorial/news-3-sample.csv';
```

In your second terminal, extract the sample and run the script again:

```sh
warc2zip news-tutorial/CC-NEWS-20251101004549-04954.warc.gz --select news-tutorial/news-1-sample.csv --output news-tutorial/news-1-sample.zip
warc2zip news-tutorial/CC-NEWS-20251101021758-04955.warc.gz --select news-tutorial/news-2-sample.csv --output news-tutorial/news-2-sample.zip
warc2zip news-tutorial/CC-NEWS-20251101033728-04956.warc.gz --select news-tutorial/news-3-sample.csv --output news-tutorial/news-3-sample.zip
python ./news-crawl-duckdb-artifacts/page_text.py news-tutorial/sample-pages.csv news-tutorial/news-?-sample.zip
```

### Compare declarations with the text

In DuckDB, take each response's HTTP language declaration, reduced to its first
two letters (`en-US` becomes `en`), and join it to the script's results:

```sql
CREATE OR REPLACE TABLE languages AS
SELECT input, filename, lower(left(trim(first(header_value)), 2)) AS content_language
FROM response_headers WHERE header_name = 'content_language' GROUP BY ALL;
CREATE OR REPLACE TABLE sample_text AS FROM read_csv('news-tutorial/sample-pages.csv');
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
rough. The `lang` attribute is almost always there and usually right, so it's a
cheap way to estimate the language mix.

### Estimate the language mix

What share of the pages aren't in English? We count only confident detections:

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
Bulgarian and Japanese, tied at 43. 96 sampled pages have no text to classify.

## Task 6: Compare other crawls

These three files cover only a few hours. Two files from other years show things
we didn't see here. To try them, download them into `news-tutorial`:

| Label used below | WARC download |
| --- | --- |
| 2022 | [CC-NEWS-20220530033208-01446.warc.gz](https://data.commoncrawl.org/crawl-data/CC-NEWS/2022/05/CC-NEWS-20220530033208-01446.warc.gz) |
| 2026 | [CC-NEWS-20261124132351-00062.warc.gz](https://data.commoncrawl.org/crawl-data/CC-NEWS/2026/11/CC-NEWS-20261124132351-00062.warc.gz) |

In your second terminal, extract the metadata:

```sh
warc2zip news-tutorial/CC-NEWS-20220530033208-01446.warc.gz --metadata-only --output news-tutorial/2022-metadata.zip
warc2zip news-tutorial/CC-NEWS-20261124132351-00062.warc.gz --metadata-only --output news-tutorial/2026-metadata.zip
```

Extract the ZIPs into folders named `2022-metadata` and `2026-metadata` in
`news-tutorial`. Back in DuckDB, create the three tables from Task 1 again, so
they include the new files, labeled `2022` and `2026`.

### A new crawler

`warcinfo.csv` describes the crawler that wrote each WARC:

```sql
SELECT regexp_extract(source, '([^/]+)-metadata/', 1) AS input, header_name, header_value
FROM read_csv('news-tutorial/*-metadata/*/warcinfo.csv', filename = 'source')
WHERE header_name IN ('_body.software', '_body.http_header_user_agent') ORDER BY ALL;
```

The 2022 file was written by StormCrawler 1.17 and the November 2025 files by
StormCrawler 1.18, both as `CCBot/3.0`. The 2026 file was written by
StormCrawler 3.7.0 as `CCBot/2.0` (CC-NEWS switched crawlers in August 2026).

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
      AND detected_mime_type = 'text/html' AND payload_size < 30000) TO 'news-tutorial/2026-small.csv';
```

In your second terminal:

```sh
warc2zip news-tutorial/CC-NEWS-20261124132351-00062.warc.gz --select news-tutorial/2026-small.csv --output news-tutorial/2026-small.zip
python ./news-crawl-duckdb-artifacts/page_text.py news-tutorial/2026-small-pages.csv news-tutorial/2026-small.zip
```

Back in DuckDB, load the results and count the challenges among all of the
file's responses:

```sql
CREATE OR REPLACE TABLE small_text_2026 AS FROM read_csv('news-tutorial/2026-small-pages.csv');
SELECT count(*) AS responses, count(challenge) AS bot_challenges,
       round(100 * count(challenge) / count(*), 1) AS pct
FROM manifest LEFT JOIN small_text_2026 USING (warc_filename, warc_record_offset)
WHERE input = '2026';
```

Then count them per host, next to each host's total responses:

```sql
SELECT host, count(challenge) AS bot_challenges, count(*) AS responses
FROM manifest LEFT JOIN small_text_2026 USING (warc_filename, warc_record_offset)
WHERE input = '2026' GROUP BY host HAVING bot_challenges > 0
ORDER BY bot_challenges DESC;
```

163 of the file's 20,191 responses (0.8%) are bot challenges. Every capture
from 05.ru (136), www.irna.ir (14), and www.soccer.ru (7) is one.

## What can we learn from this?

A few sites, not all of them clearly news, supply a large share of the
responses. Every request asks for English first, but almost no site changes its
reply because of that. Most small replies without article text are pages that
need JavaScript, not bot blocks, though other months show whole sites blocked
behind a `200`.

Few responses declare a language in their HTTP headers, but almost every page
declares one in `<html lang>`, and that declaration is usually right. About two
thirds of the pages aren't in English.

With DuckDB, the CSVs from warc2zip become tables we can query across files. Its
results tell us which captures to extract, and reading those captures tells us
what the numbers mean.

Further information: [DuckDB CSV import](https://duckdb.org/docs/data/csv/overview),
[trafilatura](https://trafilatura.readthedocs.io/),
[fastText language identification](https://fasttext.cc/docs/en/language-identification.html),
and [warc2zip options](../README.md#options).
