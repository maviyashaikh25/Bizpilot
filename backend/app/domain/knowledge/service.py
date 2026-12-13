import hashlib
from uuid import UUID

import redis.asyncio as aioredis
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import AppError
from app.domain.knowledge.chunker import CHUNKER_VERSION, chunk_segments
from app.domain.knowledge.parser import ParsedSegment, normalize_whitespace, parse_document_bytes
from app.integrations.embeddings import EmbeddingProvider, get_embedding_provider
from app.models.knowledge import KnowledgeChunk, KnowledgeDocument
from app.observability.audit import record_audit_event
from app.tenancy.context import TenantContext


async def _bump_faq_cache_version(business_id: UUID) -> None:
    settings = get_settings()
    try:
        client = aioredis.from_url(settings.redis_url, decode_responses=True)
        await client.incr(f"faq_cache_ver:{business_id}")
        await client.aclose()
    except Exception:
        # Cache invalidation failure should not block document write; TTL handles expiry
        pass


async def ingest_document(
    db: AsyncSession,
    *,
    ctx: TenantContext,
    title: str,
    filename: str | None = None,
    content_bytes: bytes | None = None,
    declared_mime: str | None = None,
    raw_text: str | None = None,
    embedding_provider: EmbeddingProvider | None = None,
) -> KnowledgeDocument:
    clean_title = title.strip()
    if content_bytes is not None:
        source_type, mime_type, segments = parse_document_bytes(
            filename=filename or "upload.txt",
            content_bytes=content_bytes,
            declared_mime=declared_mime,
        )
        checksum = hashlib.sha256(content_bytes).hexdigest()
    elif raw_text and normalize_whitespace(raw_text):
        clean_raw = normalize_whitespace(raw_text)
        source_type, mime_type = "faq", "text/plain"
        segments = [ParsedSegment(section_title=clean_title, page_number=None, text=clean_raw)]
        checksum = hashlib.sha256(clean_raw.encode("utf-8")).hexdigest()
    else:
        raise AppError("EMPTY_CONTENT", "Provide either a file upload or raw_text.", 422)

    chunks = chunk_segments(segments)
    if not chunks:
        raise AppError("EMPTY_CONTENT", "No chunks produced from document.", 422)

    embedder = embedding_provider or get_embedding_provider()
    vectors = await embedder.embed_texts([c.content for c in chunks])

    max_ver = await db.scalar(
        select(func.coalesce(func.max(KnowledgeDocument.version), 0)).where(
            KnowledgeDocument.business_id == ctx.business_id,
            KnowledgeDocument.title == clean_title,
        )
    )

    doc = KnowledgeDocument(
        business_id=ctx.business_id,
        title=clean_title,
        source_type=source_type,
        source_filename=filename,
        mime_type=mime_type,
        checksum_sha256=checksum,
        status="draft",
        version=(max_ver or 0) + 1,
        chunker_version=CHUNKER_VERSION,
        owner_id=ctx.user_id,
    )
    db.add(doc)
    await db.flush()

    for chunk, vec in zip(chunks, vectors, strict=True):
        db.add(
            KnowledgeChunk(
                business_id=ctx.business_id,
                document_id=doc.id,
                chunk_index=chunk.chunk_index,
                section_title=chunk.section_title,
                page_number=chunk.page_number,
                content=chunk.content,
                embedding=vec,
                metadata_json={"title": clean_title, "version": doc.version},
            )
        )

    record_audit_event(
        db,
        business_id=ctx.business_id,
        actor_id=ctx.user_id,
        action="knowledge.ingested",
        target_type="knowledge_document",
        target_id=doc.id,
        details={"title": clean_title, "version": doc.version, "chunks": len(chunks)},
    )
    await db.commit()
    await db.refresh(doc)
    return doc


async def publish_document(
    db: AsyncSession,
    *,
    ctx: TenantContext,
    document_id: UUID,
) -> KnowledgeDocument:
    doc = await db.scalar(
        select(KnowledgeDocument).where(
            KnowledgeDocument.id == document_id,
            KnowledgeDocument.business_id == ctx.business_id,
        )
    )
    if doc is None:
        raise AppError("NOT_FOUND", "Knowledge document not found.", 404)

    # Archive older published versions of the same logical document title
    await db.execute(
        update(KnowledgeDocument)
        .where(
            KnowledgeDocument.business_id == ctx.business_id,
            KnowledgeDocument.title == doc.title,
            KnowledgeDocument.status == "published",
            KnowledgeDocument.id != doc.id,
        )
        .values(status="archived")
    )

    doc.status = "published"
    record_audit_event(
        db,
        business_id=ctx.business_id,
        actor_id=ctx.user_id,
        action="knowledge.published",
        target_type="knowledge_document",
        target_id=doc.id,
        details={"title": doc.title, "version": doc.version},
    )
    await db.commit()
    await db.refresh(doc)
    await _bump_faq_cache_version(ctx.business_id)
    return doc


async def delete_document(
    db: AsyncSession,
    *,
    ctx: TenantContext,
    document_id: UUID,
) -> None:
    doc = await db.scalar(
        select(KnowledgeDocument).where(
            KnowledgeDocument.id == document_id,
            KnowledgeDocument.business_id == ctx.business_id,
        )
    )
    if doc is None:
        raise AppError("NOT_FOUND", "Knowledge document not found.", 404)

    title = doc.title
    version = doc.version
    await db.delete(doc)

    record_audit_event(
        db,
        business_id=ctx.business_id,
        actor_id=ctx.user_id,
        action="knowledge.deleted",
        target_type="knowledge_document",
        target_id=document_id,
        details={"title": title, "version": version},
    )
    await db.commit()
    await _bump_faq_cache_version(ctx.business_id)