# Tutorials

These tutorials introduce ways to explore web archives with [warc2zip](../README.md).
They are for researchers, journalists, students, and anyone who wants to work
with archived material without writing Python code. You can examine the metadata
in a spreadsheet program or text editor, then save the content you want to read.

## Work in a Warming World

**Start here if you're new to warc2zip or web archives.**

[Explore the Warming World archive](warming-world.md) from York University and
find five documents about work and climate change. This walkthrough covers the
whole process, from installation and downloading an example archive to reading
its metadata and saving selected PDFs.

Along the way, it introduces the archive formats and explains how captures,
headers, and saved files relate to each other. No prior knowledge of these
formats is needed.

## A few hours of the news crawl

[Explore a few hours of CC-NEWS](news-crawl.md) after you're comfortable with the
basic workflow. This more advanced example works with several larger archive
files and uses their headers to choose a small selection of pages to inspect.

The focus is on interpreting the data: what a successful response tells us,
which pages contain the expected text, and what we can learn about language.
It builds on the installation and CSV concepts introduced in the first tutorial.

## Deeper into the news crawl

[Go deeper into CC-NEWS](deeper-into-news-crawl.md) by counting across all the
responses in the same three files, using DuckDB to query the CSV metadata.

We look at which sites supply most responses, what the crawler asked for, how
many replies contain no article text, and how far declared languages can be
trusted.

## Background

[Introducing warc2zip](https://commoncrawl.org/blog/introducing-warc2zip) explains
the project and its goals.
