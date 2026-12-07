# warc2zip standalone

Use warc2zip as a desktop app or from the terminal. No Python installation is required.

![warc2zip desktop app](screenshot.png)

## Use

Download the executable for your system from [`bin/`](bin/). Open `warc2zip.exe` (Windows),
extract and open `warc2zip.app.tar.gz` (macOS), or run
`./warc2zip --desktop` (Linux). Drop WARC, ARC or WACZ files into the window.
ZIP files are saved in the same folder as the originals. Each WARC inside a WACZ
gets its own ZIP. Supporting files are saved in an extra `_wacz.zip`.

You can also open archives directly with the application:

- **Windows:** Drop one or more files onto `warc2zip.exe`, or choose it through
  **Open with**. The desktop app opens and starts converting them.
- **macOS:** Drop files onto the extracted `warc2zip.app` icon in Finder or the
  Dock, or choose the app through **Open With**. Use the app for this, rather than
  the separate CLI executable.
- **Linux:** Dropping onto an executable or using **Open With** depends on the
  file manager and its configuration. Use the open app window, or run
  `./warc2zip --desktop "archive.warc.gz"` to open the GUI and start converting.
  You can supply several file paths after `--desktop`.

On Linux and macOS, run `chmod +x warc2zip` after downloading the CLI executable.

For CLI options and remote inputs, run `warc2zip --help`. Builds have no verified developer signature.

## macOS downloads

Check `uname -m` before downloading. Choose ARM64 for `arm64` and x64 for `x86_64`.
See the [download instructions](bin/README.md#macos-downloads) for opening downloads
blocked by macOS. Current builds are not signed with an Apple Developer ID or notarized.

## Build

Build on the operating system and processor type you want to support.
Install Python 3.13, Tk, and [uv](https://docs.astral.sh/uv/) first.
For Windows ARM64, use Windows Python 3.14.7 or newer with Tcl/Tk 9 instead:

```sh
cd standalone
uv sync --locked
uv run python build.py
```

On Windows ARM64, select the interpreter explicitly with `uv sync --locked --python 3.14.10`.
Drag and drop on Windows ARM64 requires Tcl/Tk 9. Python 3.13 includes Tcl/Tk 8.6.

This builds and tests the application, then places the executables in
`dist/<platform>-<architecture>/`. Linux builds require
Tcl/Tk libraries (`sudo apt install python3-tk` on Ubuntu). Drag and drop uses X11 or XWayland.

## GitHub Actions

The **Standalone binaries** workflow in `.github/workflows/binaries.yml` runs only when
triggered manually. Open **Actions > Standalone binaries > Run workflow** and select
the branch to build. The workflow must be present on the repository's default branch
for GitHub to show the manual trigger.

Each of the six platforms produces its own artifact containing only `warc2zip.exe`
or `warc2zip`. macOS downloads also include `warc2zip.app.tar.gz`,
which contains the desktop app and everything it needs. Extract GitHub's artifact ZIP before use.
No combined artifact is created. Builds do not commit or publish the generated files.

Desktop code and build files live in this directory. The app uses `warc2zip.py`
from the parent directory to convert archives.
