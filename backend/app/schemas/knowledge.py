from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class KnowledgeDocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    business_id: UUID
    title: str
    source_type: str
    source_filename: str | None
    status: str
    version: int
    chunker_version: str
    created_at: datetime


class KnowledgeQueryRequest(BaseModel):
    question: str = Field(min_length=2, max_length=1000)


class CitationResponse(BaseModel):
    document_id: UUID
    title: str
    section_title: str | None
    page_number: int | None
    excerpt: str
    score: float


class KnowledgeQueryResponse(BaseModel):
    answer: str
    grounded: bool
    escalate: bool
    model: str | None
    citations: list[CitationResponse]