"""Synthetic documents, built in code so the repo carries no third-party text."""
import io
import zipfile

STORY = [
    "The lighthouse keeper climbed the stairs every evening. He counted each step aloud.",
    "One night a small boat appeared through the fog. Suddenly the lamp went out!",
    "When morning came, the whole village cheered. It was the happiest day anyone could remember.",
]

HTML = f"""<!doctype html><html><head><title>The Lighthouse Keeper</title></head><body>
<nav><a href="/">Home</a> <a href="/x">Subscribe to our newsletter</a></nav>
<article><h1>The Lighthouse Keeper</h1><p>{STORY[0]}</p><p>{STORY[1]}</p>
<h2>Morning</h2><p>{STORY[2]}</p></article>
<footer>Cookie settings and legal notices</footer></body></html>"""

MARKDOWN = f"# Harbour Notes\n\n{STORY[0]}\n\n## Second night\n\n- {STORY[1]}\n\n[a link](http://example.invalid)\n"
TEXT = f"Chapter 1\n\n{STORY[0]}\n\nChapter 2\n\n{STORY[2]}\n"


def docx_bytes() -> bytes:
    import docx
    document = docx.Document()
    document.add_heading("Keeper's Log", level=1)
    document.add_paragraph(STORY[0])
    document.add_heading("Later", level=1)
    document.add_paragraph(STORY[1])
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def epub_bytes() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml", '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                   '<rootfiles><rootfile full-path="OEBPS/book.opf"/></rootfiles></container>')
        items = "".join(f'<item id="c{i}" href="c{i}.xhtml" media-type="application/xhtml+xml"/>' for i in (1, 2))
        z.writestr("OEBPS/book.opf", '<package xmlns="http://www.idpf.org/2007/opf" '
                   'xmlns:dc="http://purl.org/dc/elements/1.1/"><metadata><dc:title>Tiny Book</dc:title></metadata>'
                   f'<manifest>{items}</manifest><spine><itemref idref="c1"/><itemref idref="c2"/></spine></package>')
        for i, text in ((1, STORY[0]), (2, STORY[2])):
            z.writestr(f"OEBPS/c{i}.xhtml", '<html xmlns="http://www.w3.org/1999/xhtml"><body>'
                       f"<h1>Part {i}</h1><p>{text}</p></body></html>")
    return buffer.getvalue()


def pdf_bytes(pages=(STORY[0], STORY[2])) -> bytes:
    """A minimal valid PDF with one line of Helvetica per page."""
    count = len(pages)
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(count))
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", f"<< /Type /Pages /Kids [{kids}] /Count {count} >>",
               "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i, text in enumerate(pages):
        stream = f"BT /F1 9 Tf 20 700 Td ({text}) Tj ET"
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {5 + 2 * i} 0 R "
                       "/Resources << /Font << /F1 3 0 R >> >> >>")
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1")
    start = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{o:010d} 00000 n \n" for o in offsets).encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF".encode()
    return bytes(out)
