# Warming World setup: standalone CLI

[Warming World tutorial](warming-world.md) | [All tutorials](README.md)

With the standalone CLI, you can read the WACZ without installing Python. We will
start with its metadata, then use the shared tutorial to choose and save the documents.

## Download the standalone CLI

Create a folder named `warming-tutorial` wherever you like and download the
executable for your operating system and processor into it. Download
[Warming-2021-11-19.wacz](https://yorkspace.library.yorku.ca/bitstreams/1f3e2b0c-0713-430e-88de-44556e958f2d/download)
into the same folder. warc2zip reads the WACZ directly, so there is no need to unpack it.

> [!TIP]
> warc2zip also accepts a WACZ URL, but we'll use this archive twice: first for
> metadata, then for a PDF selection. A local copy avoids a second download.

| Operating system | x64 | ARM64 |
| --- | --- | --- |
| Windows | [warc2zip.exe](../standalone/bin/windows-x64/warc2zip.exe?raw=1) | [warc2zip.exe](../standalone/bin/windows-arm64/warc2zip.exe?raw=1) |
| macOS | [warc2zip](../standalone/bin/macos-x64/warc2zip?raw=1) | [warc2zip](../standalone/bin/macos-arm64/warc2zip?raw=1) |
| Linux | [warc2zip](../standalone/bin/linux-x64/warc2zip?raw=1) | [warc2zip](../standalone/bin/linux-arm64/warc2zip?raw=1) |

On macOS or Linux, open Terminal and run `uname -m` to check the processor type.
Choose **ARM64** for `arm64` or `aarch64`, and **x64** for `x86_64`.
On an Apple Silicon Mac, choose ARM64. The x64 build requires Rosetta and can report
`Bad CPU type in executable` if Rosetta is not installed.

Open a terminal in `warming-tutorial` (Command Prompt on Windows). Run all commands
below from this folder. These builds have no verified developer signature.

**Windows (Command Prompt)**

```sh
warc2zip.exe --help
```

**macOS and Linux (bash or zsh)**

```sh
chmod +x warc2zip
./warc2zip --help
```

The command prints the available CLI options. Launching the executable without arguments
opens the desktop app. This tutorial supplies CLI arguments instead.

If macOS blocks the download, follow the [macOS CLI instructions](../standalone/bin/README.md#opening-the-cli-on-macos), then return here.

## Prepare the metadata

Run warc2zip with `--metadata-only` to extract the headers and a capture inventory without writing the content files:

**Windows (Command Prompt)**

```sh
warc2zip.exe Warming-2021-11-19.wacz --metadata-only --output metadata.zip
```

**macOS and Linux (bash or zsh)**

```sh
./warc2zip Warming-2021-11-19.wacz --metadata-only --output metadata.zip
```

The command creates `metadata.zip` with the capture inventory and header tables,
and `metadata_wacz.zip` with the WACZ's supporting files. We will use
`metadata.zip` for the analysis.

Extract `metadata.zip` into `metadata` and open the generated folder inside it.
Copy `manifest.csv` into `warming-tutorial` for the analysis. Keep the other CSVs
in the generated folder, whose name varies between runs.

Continue with [Task 2: Analyze the headers and inventory](warming-world.md#task-2-analyze-the-headers-and-inventory).
