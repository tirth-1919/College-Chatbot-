"""End-to-end integration tests for college discovery, tenant-scoped RAG, and blank-response guards."""

import uuid
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.database.connection import async_engine
from app.main import app
from app.middleware.rate_limit import close_rate_limit_redis
from tests.config import (
    AIT_COLLEGE_ID,
    ASYNC_ADMIN_URL,
    assert_disposable_loopback_target,
    verify_safety_guard,
)


@pytest.mark.asyncio
async def test_college_discovery_and_e2e_chat_blank_response_guard():
    assert verify_safety_guard().get("status") == "SAFE"
    assert_disposable_loopback_target(ASYNC_ADMIN_URL, expected_user="postgres")

    ait_id = uuid.UUID(AIT_COLLEGE_ID)
    chunk_id = uuid.uuid4()
    session_id = None
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)

    try:
        async with admin_engine.begin() as conn:
            await conn.execute(
                text(
                    """
                    INSERT INTO public.knowledge_chunks
                        (id, college_id, source_type, source_id, page_number, category,
                         heading, content_hash, chunk_text, chunk_metadata, embedding,
                         status, is_active)
                    VALUES
                        (:id, :cid, 'PDF', :src, 1, 'ADMISSIONS',
                             'Official AIT Admissions Notice', :hash,
                             'Official AIT admissions information: B.Tech hostel intake is 240 seats.',
                         '{"embedding_model":"gemini-embedding-001"}'::jsonb,
                         :emb, 'PUBLISHED', true)
                    """
                ),
                {
                    "id": chunk_id,
                    "cid": ait_id,
                    "src": uuid.uuid4(),
                    "hash": uuid.uuid4().hex,
                    "emb": "[" + ",".join(["0.05"] * 768) + "]",
                },
            )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Dynamic discovery for existing registered college & unregistered college
            disc_ok = await client.get("/api/v1/colleges/discover", params={"q": "AIT"})
            assert disc_ok.status_code == 200
            disc_data = disc_ok.json()["data"]
            assert disc_data["discovery_state"] == "VERIFIED_ACTIVE"
            assert any(m["id"] == str(ait_id) for m in disc_data["matches"])

            disc_none = await client.get(
                "/api/v1/colleges/discover", params={"q": "Unregistered College XYZ 999"}
            )
            assert disc_none.status_code == 200
            assert disc_none.json()["data"]["discovery_state"] == "NOT_REGISTERED"

            # 2. Create anonymous/visitor chat session scoped to AIT
            visitor_token = f"e2e-visitor-{uuid.uuid4().hex}"
            headers = {
                "X-Chat-Visitor-Token": visitor_token,
                "X-College-ID": str(ait_id),
            }
            sess_res = await client.post(
                "/api/v1/chat/sessions",
                headers=headers,
                json={"college_id": str(ait_id), "session_title": "E2E Test", "language": "en"},
            )
            assert sess_res.status_code in (200, 201), sess_res.text
            sess_payload = sess_res.json()["data"]
            session_id = uuid.UUID(sess_payload["id"])
            if sess_payload.get("visitor_token"):
                headers["X-Chat-Visitor-Token"] = sess_payload["visitor_token"]

            # 3. Deterministic Gemini adapter returning grounded answer
            with (
                patch(
                    "app.services.embedding_service.embedding_service.get_embedding",
                    new_callable=AsyncMock,
                    return_value=[0.05] * 768,
                ),
                patch(
                    "app.services.ai_provider_service.ai_provider_service.generate_response",
                    new_callable=AsyncMock,
                    return_value={
                        "text": "Based on official records, AIT B.Tech hostel intake is 240 seats.",
                        "provider": "GEMINI",
                        "model": "gemini-2.5-flash",
                        "prompt_tokens": 12,
                        "completion_tokens": 14,
                    },
                ),
            ):
                msg_res = await client.post(
                    f"/api/v1/chat/sessions/{session_id}/messages",
                    headers=headers,
                    json={
                        "college_id": str(ait_id),
                        "message_text": "What is the B.Tech hostel intake?",
                        "language": "en",
                    },
                )
            assert msg_res.status_code == 200
            msg_data = msg_res.json()["data"]
            assert msg_data["message_text"].strip() != ""
            assert "240 seats" in msg_data["message_text"]

            # 4. Empty Gemini response must NEVER produce a blank assistant message
            with (
                patch(
                    "app.services.embedding_service.embedding_service.get_embedding",
                    new_callable=AsyncMock,
                    return_value=[0.05] * 768,
                ),
                patch(
                    "app.services.ai_provider_service.ai_provider_service.generate_response",
                    new_callable=AsyncMock,
                    return_value={
                        "text": "   ",
                        "provider": "GEMINI",
                        "model": "gemini-2.5-flash",
                        "prompt_tokens": 10,
                        "completion_tokens": 0,
                    },
                ),
            ):
                blank_res = await client.post(
                    f"/api/v1/chat/sessions/{session_id}/messages",
                    headers=headers,
                    json={
                        "college_id": str(ait_id),
                        "message_text": "Tell me about hostel rules",
                        "language": "en",
                    },
                )
            assert blank_res.status_code == 200
            blank_data = blank_res.json()["data"]
            assert blank_data["message_text"].strip() != ""
            assert blank_data["is_verified"] is False
    finally:
        async with admin_engine.begin() as conn:
            if session_id:
                await conn.execute(
                    text("DELETE FROM public.chat_messages WHERE session_id = :sid"),
                    {"sid": session_id},
                )
                await conn.execute(
                    text("DELETE FROM public.chat_sessions WHERE id = :sid"),
                    {"sid": session_id},
                )
            await conn.execute(
                text("DELETE FROM public.knowledge_chunks WHERE id = :id"),
                {"id": chunk_id},
            )
        await close_rate_limit_redis(app)
        await async_engine.dispose()
        await admin_engine.dispose()
