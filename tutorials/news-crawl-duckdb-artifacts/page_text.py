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
