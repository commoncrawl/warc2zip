# Prebuilt applications

Download the executable for your operating system and processor type.
No Python installation is required. These builds have no verified developer signature.

| Platform | x64 | ARM64 |
| --- | --- | --- |
| Windows | [warc2zip.exe](windows-x64/warc2zip.exe?raw=1) | [warc2zip.exe](windows-arm64/warc2zip.exe?raw=1) |
| Linux | [warc2zip](linux-x64/warc2zip?raw=1) | [warc2zip](linux-arm64/warc2zip?raw=1) |
| macOS CLI | [warc2zip](macos-x64/warc2zip?raw=1) | [warc2zip](macos-arm64/warc2zip?raw=1) |
| macOS GUI | [warc2zip.app.tar.gz](macos-x64/warc2zip.app.tar.gz?raw=1) | [warc2zip.app.tar.gz](macos-arm64/warc2zip.app.tar.gz?raw=1) |

On macOS or Linux, open Terminal and run `uname -m` to check the processor type.
Choose **ARM64** for `arm64` or `aarch64`, and **x64** for `x86_64`.
On an Apple Silicon Mac, choose ARM64. The x64 build requires Rosetta and can report
`Bad CPU type in executable` if Rosetta is not installed.

Open `warc2zip.exe` on Windows. On macOS, extract `warc2zip.app.tar.gz` and open the app.
On Linux, run `chmod +x warc2zip`, then `./warc2zip --desktop`.
Drop WARC, ARC, or WACZ files into the window. The ZIP files are saved in the same folder as the originals.

Alternatively, open the archives directly with the application:

| Platform | Open files directly |
| --- | --- |
| Windows | Drop files onto `warc2zip.exe`, or choose the executable through **Open with**. |
| macOS | Drop files onto the extracted `warc2zip.app` icon in Finder or the Dock, or choose the app through **Open With**. Use the app rather than the separate CLI executable. |
| Linux | Use `./warc2zip --desktop "archive.warc.gz"` to open the GUI and convert the file. Several file paths are supported. Dropping onto the executable or using **Open With** depends on the file manager and its configuration. |

The downloads do not automatically make warc2zip the default application for archives.

For terminal use on Linux and macOS, run `chmod +x warc2zip` after downloading,
then `./warc2zip --help`. The macOS archive contains everything the app needs.
Keep the extracted `warc2zip.app` folder intact.

## macOS downloads

### Opening the app on macOS

Extract `warc2zip.app.tar.gz`, then open `warc2zip.app`. These builds are not signed
with an Apple Developer ID or notarized, so macOS may block a browser download.
After the first blocked attempt, open **System Settings > Privacy & Security**,
find the message about warc2zip, and choose **Open Anyway**. Confirm the prompt.
On older macOS versions, **Control-click > Open** may also offer this confirmation.
Only approve a download you trust.
See [Apple's instructions for opening a blocked app](https://support.apple.com/en-us/102445).

### Opening the CLI on macOS

These builds are not signed with an Apple Developer ID or notarized. After a browser
download, `chmod +x` alone may not be enough. If macOS blocks `./warc2zip --help`,
open **System Settings > Privacy & Security**, find the blocked executable, and choose
**Open Anyway**. Confirm the prompt, then run the command again.

If you trust this download and macOS still blocks the CLI, remove its download quarantine
attribute from Terminal in the folder containing `warc2zip`:

```sh
xattr -d com.apple.quarantine warc2zip
chmod +x warc2zip
./warc2zip --help
```

If `xattr` says the attribute does not exist, it has already been removed or was never set.
These steps apply only to this downloaded executable. Do not disable Gatekeeper system-wide.
See [Apple's instructions for opening a blocked app](https://support.apple.com/en-us/102445).
