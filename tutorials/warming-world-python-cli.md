# Warming World setup: Python CLI

[Warming World tutorial](warming-world.md) | [All tutorials](README.md)

Install warc2zip and extract the example archive's metadata, then return to the
shared tutorial to examine the captures and choose the documents.

## Install warc2zip

First, let's open a terminal in a folder of your choice.

We recommend using [uv](https://docs.astral.sh/uv/getting-started/installation/)
to create and activate a Python environment. This keeps the installation separate
from other Python tools:

```sh
uv venv --python 3.12 --seed && source .venv/bin/activate
```

> [!NOTE]
> On Windows, use Command Prompt and replace `source .venv/bin/activate` with
> `.venv\Scripts\activate.bat` in the command above.

With the environment active, we can install warc2zip:

```sh
pip install warc2zip
```

## Download the archive

Create a folder named `warming-tutorial` wherever you like, then switch to it
in the same terminal. Run the remaining commands from that folder with the
Python environment active.

Download [Warming-2021-11-19.wacz](https://yorkspace.library.yorku.ca/bitstreams/1f3e2b0c-0713-430e-88de-44556e958f2d/download)
into `warming-tutorial`. There is no need to unpack it, since warc2zip reads
the WACZ directly.

> [!TIP]
> warc2zip also accepts a WACZ URL, but we'll use this archive twice: first for
> metadata, then for a PDF selection. A local copy avoids a second download.

## Optional: look inside the WACZ

A WACZ is a ZIP container. To inspect its files, make a copy of the downloaded
archive, change the copy's extension from `.wacz` to `.zip`, and extract it into
`unpacked`. The WARC is at `unpacked/archive/data.warc.gz`. You can leave its
`.gz` compression in place if you want to process it separately with warc2zip.

## Prepare the metadata

Before saving any documents, let's see what's in the archive. The
`--metadata-only` option creates an inventory of the captures and tables of their
headers, without writing the captured content files:

```sh
warc2zip Warming-2021-11-19.wacz --metadata-only --output metadata.zip
```

The command creates `metadata.zip` with the capture inventory and header tables,
and `metadata_wacz.zip` with the WACZ's supporting files. We will use
`metadata.zip` for the analysis.

Extract `metadata.zip` into `metadata` and open the generated folder inside it.
Copy `manifest.csv` into `warming-tutorial` for the analysis. Keep the other CSVs
in the generated folder, whose name varies between runs.

Continue with [Task 2: Analyze the headers and inventory](warming-world.md#task-2-analyze-the-headers-and-inventory).
