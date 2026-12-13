from dataclasses import dataclass

from app.domain.knowledge.parser import ParsedSegment

CHUNKER_VERSION = "v1"


@dataclass(frozen=True)
class ChunkPayload:
    chunk_index: int
    section_title: str | None
    page_number: int | None
    content: str


def chunk_segments(
    segments: list[ParsedSegment],
    *,
    max_chars: int = 900,
    overlap_chars: int = 150,
) -> list[ChunkPayload]:
    chunks: list[ChunkPayload] = []
    index = 0

    for seg in segments:
        paragraphs = [p.strip() for p in seg.text.split("\n\n") if p.strip()]
        current = ""

        for para in paragraphs:
            if len(para) > max_chars:
                if current:
                    chunks.append(ChunkPayload(index, seg.section_title, seg.page_number, current))
                    index += 1
                    current = ""
                for slice_text in _split_long_text(para, max_chars, overlap_chars):
                    chunks.append(ChunkPayload(index, seg.section_title, seg.page_number, slice_text))
                    index += 1
                continue

            candidate = f"{current}\n\n{para}".strip() if current else para
            if len(candidate) <= max_chars:
                current = candidate
            else:
                chunks.append(ChunkPayload(index, seg.section_title, seg.page_number, current))
                index += 1
                tail = current[-overlap_chars:] if overlap_chars > 0 else ""
                current = f"{tail}\n\n{para}".strip()

        if current:
            chunks.append(ChunkPayload(index, seg.section_title, seg.page_number, current))
            index += 1

    return chunks


def _split_long_text(text: str, max_chars: int, overlap_chars: int) -> list[str]:
    pieces: list[str] = []
    start = 0
    step = max(1, max_chars - overlap_chars)
    while start < len(text):
        end = min(len(text), start + max_chars)
        pieces.append(text[start:end].strip())
        if end == len(text):
            break
        start += step
    return pieces