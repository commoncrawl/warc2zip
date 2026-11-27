# Run on each target OS: python -m PyInstaller --clean --noconfirm warc2zip.spec
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, copy_metadata

datas = [("assets/commoncrawl.png", "assets"), ("assets/commoncrawl-icon.png", "assets")]
binaries = []
hiddenimports = ["tkinter", "tkinter.filedialog", "tkinter.scrolledtext", "tkinter.ttk",
                 "fsspec.implementations.local", "fsspec.implementations.http", "s3fs", "tkinterdnd2"]
# fsspec resolves protocols dynamically; botocore ships service models and CA data.
for package in ("s3fs", "botocore", "aiobotocore", "certifi"):
    package_datas, package_binaries, package_imports = collect_all(package)
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_imports
datas += copy_metadata("warc2zip")
# PyInstaller's tkinterdnd2 hook selects the native library for this OS/architecture.

a = Analysis(["app.py"], pathex=[SPECPATH, str(Path(SPECPATH).parent)], binaries=binaries, datas=datas,
             hiddenimports=hiddenimports, excludes=["pytest", "_pytest"])
pyz = PYZ(a.pure)
is_mac = sys.platform == "darwin"
# CLI is a single executable on every OS.
exe = EXE(pyz, a.scripts, a.binaries, a.datas,
          name="warc2zip", console=True,
          upx=False, argv_emulation=False,
          **({"icon": "assets/commoncrawl-icon.ico"} if sys.platform == "win32" else {}))
if is_mac:
    desktop_exe = EXE(pyz, a.scripts, exclude_binaries=True,
                      name="warc2zip-desktop", console=False, upx=False, argv_emulation=False)
    desktop_files = COLLECT(desktop_exe, a.binaries, a.datas, name="warc2zip-desktop")
    app = BUNDLE(desktop_files, name="warc2zip.app", bundle_identifier="org.commoncrawl.warc2zip",
                 info_plist={
                     "NSHighResolutionCapable": True,
                     "CFBundleDocumentTypes": [{
                         "CFBundleTypeName": "Web archive",
                         "CFBundleTypeRole": "Viewer",
                         "LSHandlerRank": "Alternate",
                         "CFBundleTypeExtensions": ["warc", "arc", "gz", "wacz"],
                     }],
                 })
