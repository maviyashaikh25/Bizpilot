from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.integrations.embeddings import EmbeddingProvider, get_embedding_provider
from app.models.knowledge import KnowledgeChunk, KnowledgeDocument


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: UUID
    document_id: UUID
    title: str
    section_title: str | None
    page_number: int | None
    content: str
    score: float


async def retrieve_tenant_chunks(
    db: AsyncSession,
    *,
    business_id: UUID,
    query: str,
    top_k: int = 4,
    min_score: float = 0.35,
    embedding_provider: EmbeddingProvider | None = None,
) -> list[RetrievedChunk]:
    embedder = embedding_provider or get_embedding_provider()
    [query_vec] = await embedder.embed_texts([query])

    distance_expr = KnowledgeChunk.embedding.cosine_distance(query_vec)

    # Tenant & published-status filters execute inside SQL BEFORE similarity ranking
    stmt = (
        select(
            KnowledgeChunk.id,
            KnowledgeChunk.document_id,
            KnowledgeDocument.title,
            KnowledgeChunk.section_title,
            KnowledgeChunk.page_number,
            KnowledgeChunk.content,
            (1.0 - distance_expr).label("score"),
        )
        .join(
            KnowledgeDocument,
            (KnowledgeDocument.id == KnowledgeChunk.document_id)
            & (KnowledgeDocument.business_id == KnowledgeChunk.business_id),
        )
        .where(
            KnowledgeChunk.business_id == business_id,
            KnowledgeDocument.business_id == business_id,
            KnowledgeDocument.status == "published",
        )
        .order_by(distance_expr.asc())
        .limit(top_k)
    )

    rows = (await db.execute(stmt)).all()
    return [
        RetrievedChunk(
            chunk_id=r.id,
            document_id=r.document_id,
            title=r.title,
            section_title=r.section_title,
            page_number=r.page_number,
            content=r.content,
            score=float(r.score),
        )
        for r in rows
        if float(r.score) >= min_score
    ]