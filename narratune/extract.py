"""Web pages and documents -> {title, chapters: [{title, paragraphs}]}."""
from __future__ import annotations

import io
import posixpath
import re
import ssl
import urllib.parse
import urllib.request
import zipfile

MAX_BYTES = 60 * 1024 * 1024
FILE_TYPES = {".pdf", ".docx", ".epub", ".txt", ".md", ".markdown", ".html", ".htm"}
USER_AGENT = "Mozilla/5.0 (compatible; Narratune/0.1; personal reader)"


class ExtractError(ValueError):
    """A message that is safe to show to the user."""


def check_url(url: str) -> str:
    url = url.strip()
    if "://" not in url and re.match(r"^[\w-]+(\.[\w-]+)+(:\d+)?(/|$)", url):
        url = "https://" + url
    parts = urllib.parse.urlsplit(url)
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        raise ExtractError("Only http and https addresses can be added.")
    return url


class _HttpOnlyRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def from_url(url: str) -> dict:
    url = check_url(url)
    import truststore
    # Verify HTTPS against the Windows certificate store, like a browser does. Python's default store can
    # miss roots that Windows fetches on demand, or ones added by antivirus software or a proxy.
    https = urllib.request.HTTPSHandler(context=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT))
    opener = urllib.request.build_opener(_HttpOnlyRedirects, https)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with opener.open(request, timeout=30) as response:
            data = response.read(MAX_BYTES + 1)
            content_type = response.headers.get_content_type()
            charset = response.headers.get_content_charset()
            final = response.geturl()
    except ExtractError:
        raise
    except Exception as error:
        raise ExtractError(f"Could not fetch that page: {error}") from error
    if len(data) > MAX_BYTES:
        raise ExtractError("That page is larger than 60 MB.")
    name = posixpath.basename(urllib.parse.urlsplit(final).path) or urllib.parse.urlsplit(final).hostname
    suffix = posixpath.splitext(name)[1].lower()
    if content_type == "application/pdf" or suffix == ".pdf":
        return from_bytes(data, name if suffix == ".pdf" else name + ".pdf")
    if content_type == "application/epub+zip" or suffix == ".epub":
        return from_bytes(data, "book.epub")
    if content_type in ("text/plain", "text/markdown"):
        return from_bytes(data, name if suffix in (".md", ".txt") else name + ".txt")
    return _html(data.decode(charset, "replace") if charset else data, name, final)


def from_bytes(data: bytes, filename: str) -> dict:
    suffix = posixpath.splitext(filename.lower())[1]
    if suffix not in FILE_TYPES:
        raise ExtractError(f"Unsupported file type '{suffix or filename}'. Use pdf, docx, epub, txt, md or html.")
    stem = posixpath.splitext(filename)[0]
    reader = {".pdf": _pdf, ".docx": _docx, ".epub": _epub, ".md": _markdown, ".markdown": _markdown,
              ".txt": _text}.get(suffix)
    try:
        return reader(data, stem) if reader else _html(data, stem)
    except ExtractError:
        raise
    except Exception as error:
        raise ExtractError(f"Could not read {filename}: {type(error).__name__}: {error}") from error


def _result(title: str, chapters: list[tuple[str, list[str]]]) -> dict:
    kept = [{"title": t, "paragraphs": [p for p in ps if p.strip()]} for t, ps in chapters]
    kept = [c for c in kept if c["paragraphs"]]
    if not kept:
        raise ExtractError("No readable text found (scanned PDFs need OCR first).")
    return {"title": title.strip()[:200] or "Untitled", "chapters": kept}


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16"):
        if encoding == "utf-16" and data[:2] not in (b"\xff\xfe", b"\xfe\xff"):
            continue
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            pass
    return data.decode("cp1252", "replace")


def _split_headings(lines, title: str) -> dict:
    """lines: (is_heading, text) pairs."""
    chapters: list[tuple[str, list[str]]] = [("", [])]
    for is_heading, text in lines:
        if is_heading:
            chapters.append((text, [text]))  # the heading is read aloud too
        else:
            chapters[-1][1].append(text)
    return _result(title, chapters)


def _text(data: bytes, title: str) -> dict:
    blocks = re.split(r"\n\s*\n", _decode(data).replace("\r\n", "\n"))
    heading = re.compile(r"^(chapter|part)\s+([0-9]+|[ivxlc]+|one|two|three|four|five|six|seven|eight|nine|ten)\b", re.I)
    lines = [(bool(heading.match(b.strip())) and len(b) < 80, " ".join(b.split())) for b in blocks]
    return _split_headings(lines, title)


def _markdown(data: bytes, title: str) -> dict:
    text = _decode(data).replace("\r\n", "\n")
    text = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S)
    text = re.sub(r"```.*?```", "\n(code block omitted)\n", text, flags=re.S)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"<[^>\n]+>|(\*\*|__|\*|`|~~)", "", text)
    lines = []
    for block in re.split(r"\n\s*\n|\n(?=#{1,6} |\s*[-+] |\s*\d+\. )|(?<=\n)(?=#{1,6} )", text):
        first, _, rest = block.strip().partition("\n")
        match = re.match(r"#{1,6}\s+(.*)", first)
        if match:
            lines.append((True, match.group(1).strip("# ")))
            block = rest
        block = re.sub(r"(?m)^\s*(?:>|[-+]|\d+\.)\s+", "", block)
        block = re.sub(r"(?m)^[\s|:=-]+$", "", block).replace("|", ", ")
        lines.append((False, " ".join(block.split())))
    first_heading = next((t for h, t in lines if h), title)
    return _split_headings(lines, first_heading)


def _blocks(root) -> list[tuple[bool, str]]:
    """(is_heading, text) for each block. A block nested inside another (a paragraph inside a heading
    wrapper, say) becomes its own line, so separate pieces are never glued into one run-on sentence."""
    lines: list[tuple[bool, str]] = []

    def walk(node, heading: bool, parts: list[str]) -> None:
        parts.append(node.text or "")
        for child in node:
            if child.tag in ("head", "p", "item", "quote", "list"):
                flush(heading, parts)
                inner: list[str] = []
                walk(child, child.tag == "head", inner)
                flush(child.tag == "head", inner)
            else:
                walk(child, heading, parts)
            parts.append(child.tail or "")

    def flush(heading: bool, parts: list[str]) -> None:
        text = " ".join("".join(parts).split())
        if text:
            lines.append((heading, text))
        parts.clear()

    rest: list[str] = []
    walk(root, False, rest)
    flush(False, rest)
    return lines


def _html(data, title: str, url: str | None = None) -> dict:
    import trafilatura
    xml = trafilatura.extract(data, url=url, output_format="xml", include_comments=False,
                              include_tables=False, favor_recall=True)
    if not xml:
        raise ExtractError("No readable article text found on that page.")
    from lxml import etree
    root = etree.fromstring(xml.encode(), etree.XMLParser(resolve_entities=False, no_network=True))
    meta = trafilatura.extract_metadata(data)
    title = (meta.title if meta and meta.title else root.get("title")) or title
    lines = _blocks(root.find("main"))
    return _split_headings(lines, title)


def _pdf(data: bytes, title: str) -> dict:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted and not reader.decrypt(""):
        raise ExtractError("That PDF is password protected.")
    pages = []
    for page in reader.pages:
        text = page.extract_text() or ""
        text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
        lines = [ln.strip() for ln in text.split("\n") if not re.fullmatch(r"\s*(page\s*)?\d+\s*", ln, re.I)]
        width = max((len(ln) for ln in lines), default=0)
        paragraphs, current = [], []
        for line in lines:
            if line:
                current.append(line)
            # A blank line, or a short line that ends a sentence, closes a paragraph.
            if not line or (len(line) < width * 0.75 and re.search(r"[.!?][\"'”]?$", line)):
                if current:
                    paragraphs.append(" ".join(current))
                current = []
        if current:
            paragraphs.append(" ".join(current))
        pages.append(paragraphs)
    marks = []
    for entry in reader.outline or []:
        if not isinstance(entry, list):
            number = reader.get_destination_page_number(entry)
            if number is not None and number >= 0:
                marks.append((number, str(entry.title)))
    marks.sort(key=lambda m: m[0])
    if len(marks) < 2:
        marks = [(i, f"Page {i + 1}") for i in range(len(pages))]
    elif marks[0][0] > 0:
        marks.insert(0, (0, "Front matter"))
    bounds = [m[0] for m in marks[1:]] + [len(pages)]
    chapters = [(name, [p for page in pages[start:end] for p in page]) for (start, name), end in zip(marks, bounds)]
    meta = reader.metadata.title if reader.metadata else None
    return _result(meta or title, chapters)


def _docx(data: bytes, title: str) -> dict:
    import docx
    _check_zip(data)
    document = docx.Document(io.BytesIO(data))
    lines = [(p.style is not None and p.style.name.startswith(("Heading", "Title")), p.text.strip())
             for p in document.paragraphs if p.text.strip()]
    lines += [(False, ", ".join(dict.fromkeys(c.text.strip() for c in row.cells if c.text.strip())))
              for table in document.tables for row in table.rows]
    return _split_headings(lines, document.core_properties.title or title)


def _check_zip(data: bytes) -> zipfile.ZipFile:
    archive = zipfile.ZipFile(io.BytesIO(data))
    if sum(i.file_size for i in archive.infolist()) > 300 * 1024 * 1024:
        raise ExtractError("That file expands to more than 300 MB.")
    return archive


def _epub(data: bytes, title: str) -> dict:
    from lxml import etree, html
    archive = _check_zip(data)
    parser = etree.XMLParser(resolve_entities=False, no_network=True)

    def xml(name):
        return etree.fromstring(archive.read(name), parser)

    opf_path = xml("META-INF/container.xml").find(".//{*}rootfile").get("full-path")
    opf = xml(opf_path)
    manifest = {i.get("id"): i.get("href") for i in opf.findall(".//{*}manifest/{*}item")}
    found = opf.find(".//{http://purl.org/dc/elements/1.1/}title")
    chapters = []
    for ref in opf.findall(".//{*}spine/{*}itemref"):
        href = urllib.parse.unquote(manifest.get(ref.get("idref"), ""))
        name = posixpath.normpath(posixpath.join(posixpath.dirname(opf_path), href))
        if not href or name not in archive.namelist():
            continue
        body = html.fromstring(archive.read(name)).find(".//body")
        if body is None:
            continue
        for junk in body.xpath(".//script|.//style|.//nav"):
            junk.drop_tree()
        blocks = body.xpath(".//*[self::h1 or self::h2 or self::h3 or self::p or self::li or self::blockquote]"
                            "[not(ancestor::p or ancestor::li or ancestor::blockquote)]")
        paragraphs = [" ".join(b.text_content().split()) for b in blocks] or [" ".join(body.text_content().split())]
        heading = next((" ".join(b.text_content().split()) for b in blocks if b.tag in ("h1", "h2", "h3")), "")
        chapters.append((heading or f"Section {len(chapters) + 1}", paragraphs))
    return _result(found.text if found is not None and found.text else title, chapters)
