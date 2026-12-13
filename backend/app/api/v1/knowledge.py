from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.domain.knowledge.qa import answer_grounded_faq
from app.domain.knowledge.service import delete_document, ingest_document, publish_document
from app.models.knowledge import KnowledgeDocument
from app.schemas.knowledge import (
    CitationResponse,
    KnowledgeDocumentResponse,
    KnowledgeQueryRequest,
    KnowledgeQueryResponse,
)
from app.tenancy.context import TenantContext, get_current_tenant_context, require_roles

router = APIRouter(prefix="/knowledge", tags=["knowledge"])


@router.get("/documents", response_model=list[KnowledgeDocumentResponse])
async def list_documents(
    ctx: TenantContext = Depends(require_roles("owner", "manager", "staff")),
    db: AsyncSession = Depends(get_db),
) -> list[KnowledgeDocumentResponse]:
    rows = (
        await db.scalars(
            select(KnowledgeDocument)
            .where(KnowledgeDocument.business_id == ctx.business_id)
            .order_by(KnowledgeDocument.created_at.desc())
        )
    ).all()
    return [KnowledgeDocumentResponse.model_validate(r) for r in rows]


@router.post("/documents", response_model=KnowledgeDocumentResponse, status_code=status.HTTP_201_CREATED)
async def upload_document(
    title: str = Form(..., min_length=2, max_length=255),
    raw_text: str | None = Form(default=None),
    file: UploadFile | None = File(default=None),
    ctx: TenantContext = Depends(require_roles("owner", "manager")),
    db: AsyncSession = Depends(get_db),
) -> KnowledgeDocumentResponse:
    content_bytes = await file.read() if file is not None else None
    doc = await ingest_document(
        db,
        ctx=ctx,
        title=title,
        filename=file.filename if file else None,
        content_bytes=content_bytes,
        declared_mime=file.content_type if file else None,
        raw_text=raw_text,
    )
    return KnowledgeDocumentResponse.model_validate(doc)


@router.post("/documents/{document_id}/publish", response_model=KnowledgeDocumentResponse)
async def publish_document_endpoint(
    document_id: UUID,
    ctx: TenantContext = Depends(require_roles("owner", "manager")),
    db: AsyncSession = Depends(get_db),
) -> KnowledgeDocumentResponse:
    doc = await publish_document(db, ctx=ctx, document_id=document_id)
    return KnowledgeDocumentResponse.model_validate(doc)


@router.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document_endpoint(
    document_id: UUID,
    ctx: TenantContext = Depends(require_roles("owner", "manager")),
    db: AsyncSession = Depends(get_db),
) -> None:
    await delete_document(db, ctx=ctx, document_id=document_id)


@router.post("/query", response_model=KnowledgeQueryResponse)
async def query_knowledge(
    payload: KnowledgeQueryRequest,
    ctx: TenantContext = Depends(get_current_tenant_context),
    db: AsyncSession = Depends(get_db),
) -> KnowledgeQueryResponse:
    res = await answer_grounded_faq(db, business_id=ctx.business_id, question=payload.question)
    return KnowledgeQueryResponse(
        answer=res.answer,
        grounded=res.grounded,
        escalate=res.escalate,
        model=res.model,
        citations=[
            CitationResponse(
                document_id=c.document_id,
                title=c.title,
                section_title=c.section_title,
                page_number=c.page_number,
                excerpt=c.content[:220],
                score=round(c.score, 4),
            )
            for c in res.citations
        ],
    )