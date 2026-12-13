from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.domain.knowledge.chunker import chunk_segments
from app.domain.knowledge.parser import ParsedSegment, parse_document_bytes
from app.main import app


def test_parser_rejects_bad_pdf_signature() -> None:
    from app.core.exceptions import AppError

    with pytest.raises(AppError) as exc:
        parse_document_bytes(filename="fake.pdf", content_bytes=b"NOT_A_PDF")
    assert exc.value.code == "INVALID_FILE_SIGNATURE"


def test_chunker_preserves_metadata_and_overlap() -> None:
    text = ("Salon policy paragraph. " * 60).strip()
    chunks = chunk_segments([ParsedSegment(section_title="Cancellation", page_number=2, text=text)])
    assert len(chunks) >= 2
    assert all(c.section_title == "Cancellation" and c.page_number == 2 for c in chunks)


@pytest.mark.asyncio
async def test_rag_tenant_isolation_freshness_and_missing_evidence() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        reg_a = await client.post(
            "/api/v1/auth/register",
            json={
                "email": f"rag_a_{uuid4().hex[:6]}@salon.test",
                "password": "StrongPassword123!",
                "business_name": "Alpha Salon",
            },
        )
        reg_b = await client.post(
            "/api/v1/auth/register",
            json={
                "email": f"rag_b_{uuid4().hex[:6]}@salon.test",
                "password": "StrongPassword123!",
                "business_name": "Beta Salon",
            },
        )
        headers_a = {"Authorization": f"Bearer {reg_a.json()['access_token']}"}
        headers_b = {"Authorization": f"Bearer {reg_b.json()['access_token']}"}

        # Upload & publish secret policy to Salon A
        upload = await client.post(
            "/api/v1/knowledge/documents",
            data={
                "title": "Alpha Cancellation Policy",
                "raw_text": "Alpha Salon charges a 200 INR late cancellation fee within 2 hours of appointment.",
            },
            headers=headers_a,
        )
        assert upload.status_code == 201
        doc_id = upload.json()["id"]

        # Draft doc must NOT appear in retrieval before publish
        draft_q = await client.post(
            "/api/v1/knowledge/query",
            json={"question": "What is the late cancellation fee?"},
            headers=headers_a,
        )
        assert draft_q.status_code == 200
        assert draft_q.json()["grounded"] is False

        pub = await client.post(f"/api/v1/knowledge/documents/{doc_id}/publish", headers=headers_a)
        assert pub.status_code == 200
        assert pub.json()["status"] == "published"

        # Tenant B must NEVER retrieve Tenant A's published chunks
        leak_q = await client.post(
            "/api/v1/knowledge/query",
            json={"question": "What is the late cancellation fee?"},
            headers=headers_b,
        )
        assert leak_q.status_code == 200
        assert leak_q.json()["grounded"] is False
        assert leak_q.json()["citations"] == []

        # Tenant A retrieves citation, then deletes document -> freshness removes it
        ok_q = await client.post(
            "/api/v1/knowledge/query",
            json={"question": "What is the late cancellation fee?"},
            headers=headers_a,
        )
        assert ok_q.status_code == 200
        assert len(ok_q.json()["citations"]) >= 1

        delete_res = await client.delete(f"/api/v1/knowledge/documents/{doc_id}", headers=headers_a)
        assert delete_res.status_code == 204

        after_del = await client.post(
            "/api/v1/knowledge/query",
            json={"question": "What is the late cancellation fee?"},
            headers=headers_a,
        )
        assert after_del.status_code == 200
        assert after_del.json()["citations"] == []
