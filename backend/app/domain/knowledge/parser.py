import io
import re
from dataclasses import dataclass
from pathlib import Path

from bs4 import BeautifulSoup
from docx import Document as DocxDocument
from pypdf import PdfReader

from app.core.config import get_settings
from app.core.exceptions import AppError

ALLOWED_EXTENSIONS = {".pdf", ".docx", ".html", ".htm", ".txt", ".md"}


@dataclass(frozen=True)
class ParsedSegment:
    section_title: str | None
    page_number: int | None
    text: str


def normalize_whitespace(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def parse_document_bytes(
    *,
    filename: str,
    content_bytes: bytes,
    declared_mime: str | None = None,
) -> tuple[str, str, list[ParsedSegment]]:
    settings = get_settings()
    if not content_bytes:
        raise AppError("EMPTY_FILE", "Uploaded document is empty.", 422)
    if len(content_bytes) > settings.max_upload_bytes:
        raise AppError("FILE_TOO_LARGE", "Uploaded file exceeds maximum allowed size.", 413)

    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise AppError("UNSUPPORTED_FILE_TYPE", f"Unsupported file extension: {ext}", 422)

    if ext == ".pdf":
        if not content_bytes.startswith(b"%PDF"):
            raise AppError("INVALID_FILE_SIGNATURE", "File content is not a valid PDF.", 422)
        return "pdf", "application/pdf", _parse_pdf(content_bytes)

    if ext == ".docx":
        if not content_bytes.startswith(b"PK\x03\x04"):
            raise AppError("INVALID_FILE_SIGNATURE", "File content is not a valid DOCX archive.", 422)
        return (
            "docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            _parse_docx(content_bytes),
        )

    try:
        decoded = content_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise AppError("INVALID_ENCODING", "Text/HTML files must be valid UTF-8.", 422) from exc

    if ext in {".html", ".htm"}:
        return "html", "text/html", _parse_html(decoded)

    clean = normalize_whitespace(decoded)
    if not clean:
        raise AppError("EMPTY_CONTENT", "No extractable text found in document.", 422)
    return "faq", declared_mime or "text/plain", [ParsedSegment(None, None, clean)]


def _parse_pdf(content_bytes: bytes) -> list[ParsedSegment]:
    try:
        reader = PdfReader(io.BytesIO(content_bytes))
    except Exception as exc:
        raise AppError("MALFORMED_PDF", "Could not parse PDF file.", 422) from exc

    segments: list[ParsedSegment] = []
    for idx, page in enumerate(reader.pages, start=1):
        text = normalize_whitespace(page.extract_text() or "")
        if text:
            segments.append(ParsedSegment(section_title=f"Page {idx}", page_number=idx, text=text))
    if not segments:
        raise AppError("EMPTY_CONTENT", "PDF contains no extractable text.", 422)
    return segments


def _parse_docx(content_bytes: bytes) -> list[ParsedSegment]:
    try:
        doc = DocxDocument(io.BytesIO(content_bytes))
    except Exception as exc:
        raise AppError("MALFORMED_DOCX", "Could not parse DOCX file.", 422) from exc

    segments: list[ParsedSegment] = []
    current_heading: str | None = None
    buffer: list[str] = []

    for para in doc.paragraphs:
        text = normalize_whitespace(para.text)
        if not text:
            continue
        style_name = para.style.name if para.style else ""
        if style_name.startswith("Heading"):
            if buffer:
                segments.append(ParsedSegment(current_heading, None, "\n".join(buffer)))
                buffer = []
            current_heading = text[:255]
        else:
            buffer.append(text)

    if buffer:
        segments.append(ParsedSegment(current_heading, None, "\n".join(buffer)))
    if not segments:
        raise AppError("EMPTY_CONTENT", "DOCX contains no extractable text.", 422)
    return segments


def _parse_html(html: str) -> list[ParsedSegment]:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "noscript"]):
        tag.decompose()

    text = normalize_whitespace(soup.get_text(separator="\n"))
    if not text:
        raise AppError("EMPTY_CONTENT", "HTML contains no extractable text.", 422)
    title = soup.title.string.strip()[:255] if soup.title and soup.title.string else None
    return [ParsedSegment(section_title=title, page_number=None, text=text)]