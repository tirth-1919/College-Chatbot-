"""Archive cutoff and tenant-scoped persistence checks against the test DB."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import insert, text
from sqlalchemy.ext.asyncio import create_async_engine

from app.database.session import AsyncSessionFactory, set_rls_context
from app.models.chat import ChatSession
from app.repositories.chat_repository import ChatRepository
from tests.config import (
    AIT_COLLEGE_ID,
    ASYNC_ADMIN_URL,
    assert_disposable_loopback_target,
    verify_safety_guard,
)


async def _snapshot_sessions(connection, college_id, *, user_id, inactive_before):
    user_filter = "user_id IS NULL" if user_id is None else "user_id = :user_id"
    result = await connection.execute(
        text(
            f"""
            SELECT id, archived_at, updated_at
            FROM chat_sessions
            WHERE college_id = :college_id
              AND {user_filter}
              AND is_active IS TRUE
              AND archived_at IS NULL
              AND updated_at < :inactive_before
            """
        ),
        {
            "college_id": college_id,
            "user_id": user_id,
            "inactive_before": inactive_before,
        },
    )
    return {row.id: (row.archived_at, row.updated_at) for row in result.all()}


@pytest.mark.asyncio
async def test_signed_in_and_anonymous_archives_use_separate_cutoffs_and_tenant_context():
    assert verify_safety_guard().get("status") == "SAFE"
    assert_disposable_loopback_target(ASYNC_ADMIN_URL, expected_user="postgres")
    college_id = uuid.UUID(AIT_COLLEGE_ID)
    now = datetime.now(timezone.utc)
    signed_cutoff = now - timedelta(days=90)
    anonymous_cutoff = now - timedelta(hours=24)
    signed_session_id, anonymous_session_id = uuid.uuid4(), uuid.uuid4()
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    snapshots = {}
    owner_id = None

    try:
        async with admin_engine.begin() as connection:
            owner_id = await connection.scalar(
                text(
                    """
                    SELECT user_id
                    FROM chat_sessions
                    WHERE college_id = :college_id AND user_id IS NOT NULL
                    LIMIT 1
                    """
                ),
                {"college_id": college_id},
            )
            if owner_id is None:
                pytest.skip("isolated AIT tenant has no signed-in session fixture")

            snapshots["signed"] = await _snapshot_sessions(
                connection,
                college_id,
                user_id=owner_id,
                inactive_before=signed_cutoff,
            )
            snapshots["anonymous"] = await _snapshot_sessions(
                connection,
                college_id,
                user_id=None,
                inactive_before=anonymous_cutoff,
            )

            old_activity = now - timedelta(days=100)
            await connection.execute(
                insert(ChatSession),
                [
                    {
                        "id": signed_session_id,
                        "college_id": college_id,
                        "user_id": owner_id,
                        "session_title": "isolated archive integration",
                        "session_title_customized": False,
                        "language": "en",
                        "is_active": True,
                        "visitor_token_hash": None,
                        "created_at": old_activity,
                        "updated_at": old_activity,
                        "summary_message_count": 0,
                    },
                    {
                        "id": anonymous_session_id,
                        "college_id": college_id,
                        "user_id": None,
                        "visitor_token_hash": uuid.uuid4().hex,
                        "session_title": "isolated anonymous archive integration",
                        "session_title_customized": False,
                        "language": "en",
                        "is_active": True,
                        "created_at": old_activity,
                        "updated_at": old_activity,
                        "summary_message_count": 0,
                    },
                ],
            )

        async with AsyncSessionFactory() as app_session:
            async with app_session.begin():
                await set_rls_context(
                    app_session,
                    college_id=college_id,
                    user_id=owner_id,
                    is_super_admin=False,
                )
                archived = await ChatRepository(
                    app_session
                ).archive_inactive_sessions_for_college(college_id, signed_cutoff)
                assert archived >= 1

        async with AsyncSessionFactory() as app_session:
            async with app_session.begin():
                await set_rls_context(
                    app_session,
                    college_id=college_id,
                    user_id=uuid.uuid4(),
                    is_super_admin=True,
                )
                archived = await ChatRepository(
                    app_session
                ).archive_expired_anonymous_sessions_for_college(
                    college_id,
                    anonymous_cutoff,
                )
                assert archived >= 1

        async with admin_engine.connect() as connection:
            results = await connection.execute(
                text(
                    """
                    SELECT id, archived_at
                    FROM chat_sessions
                    WHERE id IN (:signed_id, :anonymous_id)
                    """
                ),
                {
                    "signed_id": signed_session_id,
                    "anonymous_id": anonymous_session_id,
                },
            )
            archived_at = {row.id: row.archived_at for row in results.all()}
            assert archived_at[signed_session_id] is not None
            assert archived_at[anonymous_session_id] is not None
    finally:
        async with admin_engine.begin() as connection:
            for snapshot in snapshots.values():
                for existing_id, (archived_at, updated_at) in snapshot.items():
                    await connection.execute(
                        text(
                            """
                            UPDATE chat_sessions
                            SET archived_at = :archived_at, updated_at = :updated_at
                            WHERE id = :session_id
                            """
                        ),
                        {
                            "archived_at": archived_at,
                            "updated_at": updated_at,
                            "session_id": existing_id,
                        },
                    )
            await connection.execute(
                text("DELETE FROM chat_sessions WHERE id IN (:signed_id, :anonymous_id)"),
                {
                    "signed_id": signed_session_id,
                    "anonymous_id": anonymous_session_id,
                },
            )
        await admin_engine.dispose()
