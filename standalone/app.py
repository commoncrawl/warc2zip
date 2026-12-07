"""Frozen application entry point; the installed Python CLI stays unchanged."""

# Frozen multiprocessing helpers must be handled before importing the converter.
if __name__ == "__main__":
    import multiprocessing

    multiprocessing.freeze_support()

import sys
from pathlib import Path

import warc2zip

ARCHIVE_EXTENSIONS = (".warc.gz", ".warc", ".arc.gz", ".arc", ".wacz")


def explorer_launch():
    """An Explorer-launched console contains only the PyInstaller parent/child."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return False
    import ctypes

    processes = (ctypes.c_ulong * 3)()
    count = ctypes.windll.kernel32.GetConsoleProcessList(processes, len(processes))
    return 0 < count <= 2


def desktop_output(input_file):
    path = Path(input_file).resolve()
    return path.parent / warc2zip.default_output_path(str(path))


def convert_files(paths, report):
    """Continue after a failed file; report results individually to the desktop."""
    failed = False
    for item in paths:
        path = Path(item).resolve()
        output = desktop_output(path)
        report("status", f"Converting {path.name} …")
        try:
            if not path.is_file():
                raise ValueError(f"Not a file: {path}")
            if not path.name.lower().endswith(ARCHIVE_EXTENSIONS):
                raise ValueError(f"Expected a WARC, ARC or WACZ file: {path}")
            skipped = warc2zip.main(str(path), str(output))
            if skipped:
                raise RuntimeError(f"Some CSV rows could not be written. Check the output: {output}")
        except Exception as exc:
            failed = True
            report("error", f"{path}: {exc}")
        else:
            # WACZ can produce several ZIPs with numbered names. Report the destination
            # directory rather than a base filename that may not itself be created.
            report("success", f"{path.name}: ZIP files saved in {path.parent}")
    return 1 if failed else 0


def desktop(paths):
    """A single drop surface; conversion runs off the Tk event thread."""
    import contextlib
    import os
    import queue
    import threading
    import tkinter as tk
    import webbrowser

    from tkinterdnd2 import COPY, DND_FILES, TkinterDnD

    root = TkinterDnD.Tk()
    root.title("warc2zip")
    root.geometry("600x430")
    root.minsize(600, 430)
    root.configure(background="white")
    navy, blue, muted, line, danger = "#152a47", "#3789b5", "#566b7b", "#dce6ed", "#a83232"
    family = {"win32": "Segoe UI", "darwin": "Helvetica Neue"}.get(sys.platform, "DejaVu Sans")
    events = queue.Queue()
    pending = list(paths)
    busy = False
    errors = []
    succeeded = 0

    def label(parent, text=None, **options):
        return tk.Label(
            parent,
            text=text,
            background="white",
            foreground=navy,
            font=(family, 10),
            anchor="w",
            justify="left",
            **options,
        )

    header = tk.Frame(root, background="white")
    header.pack(fill="x", padx=36, pady=(28, 22))
    title = label(header, "warc2zip")
    title.configure(font=(family, 30))
    title.pack(side="left")
    logo_path = Path(__file__).resolve().parent / "assets" / "commoncrawl.png"
    logo_source = tk.PhotoImage(master=root, file=str(logo_path))
    logo = logo_source.subsample(4, 4)
    logo_label = label(header, image=logo)
    logo_label.image = logo
    logo_label.pack(side="right")
    root.iconphoto(True, tk.PhotoImage(master=root, file=str(logo_path.with_name("commoncrawl-icon.png"))))

    zone = tk.Canvas(
        root,
        name="dropzone",
        height=164,
        background="#f8fafc",
        highlightbackground=line,
        highlightcolor=blue,
        highlightthickness=1,
        borderwidth=0,
    )
    zone.pack(fill="both", expand=True, padx=36)

    def draw_zone(_event=None):
        zone.delete("all")
        x, y = zone.winfo_width() / 2, zone.winfo_height() / 2
        zone.create_line(x, y - 55, x, y - 29, fill=blue, width=2)
        zone.create_line(x - 8, y - 37, x, y - 29, x + 8, y - 37, fill=blue, width=2)
        zone.create_text(x, y + 1, text="Drop files here", fill=navy, font=(family, 20))
        zone.create_text(x, y + 34, text="WARC · ARC · WACZ  →  ZIP", fill=muted, font=(family, 10))

    zone.bind("<Configure>", draw_zone)
    hint = label(root, "ZIP files are saved next to your archives.")
    hint.configure(foreground=muted, font=(family, 9))
    hint.pack(anchor="w", padx=36, pady=(12, 0))

    progress = tk.Canvas(root, height=2, background="white", highlightthickness=0, borderwidth=0)
    progress.pack(fill="x", padx=36, pady=(10, 0))
    status = tk.StringVar(value="")
    status_label = label(root, textvariable=status, name="status", wraplength=528, height=3)
    status_label.configure(foreground=muted, font=(family, 9))
    status_label.pack(fill="x", padx=36, pady=(0, 6))

    footer = tk.Frame(root, background="white")
    # Reserve attribution space before distributing the remaining height to the drop zone.
    footer.pack(fill="x", side="bottom", before=header, padx=36, pady=(0, 22))
    credit = label(footer, "warc2zip is brought to you by the Common Crawl Foundation")
    credit.configure(font=(family, 9), foreground=muted)
    credit.pack(anchor="w")
    link = label(footer, "commoncrawl.org", cursor="hand2")
    link.configure(font=(family, 9), foreground=blue)
    link.pack(anchor="w", pady=(2, 0))
    link.bind("<Button-1>", lambda _event: webbrowser.open("https://commoncrawl.org"))

    def open_documents(*filenames):
        pending.extend(filenames)

    def dropped(event):
        # Native DnD supplies a Tcl list: spaces, Unicode and braces in paths must survive.
        open_documents(*root.tk.splitlist(event.data))
        zone.configure(highlightbackground=line)
        return COPY

    zone.drop_target_register(DND_FILES)
    zone.dnd_bind("<<Drop>>", dropped)
    zone.dnd_bind("<<DropEnter>>", lambda _event: zone.configure(highlightbackground=blue) or COPY)
    zone.dnd_bind("<<DropLeave>>", lambda _event: zone.configure(highlightbackground=line))
    if sys.platform == "darwin":
        # Also accept drops onto the Finder app icon, including while already running.
        root.createcommand("::tk::mac::OpenDocument", open_documents)

    def report(kind, value):
        events.put((kind, value))

    def work(batch):
        try:
            # The desktop only presents status and errors, without a technical console/log pane.
            with open(os.devnull, "w") as sink, open(os.devnull) as empty_stdin:
                original_stdin = sys.stdin
                # The core expects stdin.buffer even for local input. A windowed macOS
                # executable has no stdin; adapt here without changing the core project.
                if original_stdin is None:
                    sys.stdin = empty_stdin
                try:
                    with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
                        convert_files(batch, report)
                finally:
                    sys.stdin = original_stdin
        finally:
            report("done", "")

    def close():
        if busy or pending:
            status.set("Still converting. The window can be closed when conversion finishes.")
        else:
            root.destroy()

    root.protocol("WM_DELETE_WINDOW", close)

    def poll():
        nonlocal busy, succeeded
        for _ in range(200):
            try:
                kind, value = events.get_nowait()
            except queue.Empty:
                break
            if kind == "status":
                status.set(value)
            elif kind == "error":
                errors.append(value)
            elif kind == "success":
                succeeded += 1
            elif kind == "done":
                busy = False
                status_label.configure(foreground=danger if errors else muted)
                status.set(
                    f"{len(errors)} failed, {succeeded} converted. {errors[0]}"
                    if errors
                    else "Done. ZIP files saved next to your archives."
                )
        if pending and not busy:
            batch = pending[:]
            pending.clear()
            errors.clear()
            succeeded = 0
            busy = True
            status_label.configure(foreground=muted)
            threading.Thread(target=work, args=(batch,), daemon=True).start()
        progress.delete("all")
        if busy:
            # A quiet two-pixel activity indicator, with no native widget border.
            import time

            width = progress.winfo_width()
            x = (time.monotonic() * 200) % (width + 100) - 100
            progress.create_rectangle(x, 0, x + 100, 2, fill=blue, outline="")
        root.after(100, poll)

    # Respect the fonts/DPI of the current desktop instead of clipping the last line
    # when its requested height exceeds our compact default window size.
    root.update_idletasks()
    root.minsize(600, max(430, root.winfo_reqheight()))
    root.after(100, poll)
    root.mainloop()
    return 0


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    desktop_mode = "--desktop" in args
    if desktop_mode:
        args.remove("--desktop")
    mac_app = sys.platform == "darwin" and ".app/Contents/MacOS/" in sys.executable
    from_explorer = explorer_launch()
    if desktop_mode or mac_app or (from_explorer and not any(a.startswith("-") for a in args)):
        if from_explorer:
            import ctypes

            ctypes.windll.kernel32.GetConsoleWindow.restype = ctypes.c_void_p
            console = ctypes.windll.kernel32.GetConsoleWindow()
            ctypes.windll.user32.ShowWindow(ctypes.c_void_p(console), 0)
        return desktop(args)
    if not args:
        return desktop([])
    # Preserve every CLI flag and exit status, including stdin and remote URIs.
    sys.argv = [sys.argv[0], *args]
    return warc2zip.cli()


if __name__ == "__main__":
    sys.exit(main())
