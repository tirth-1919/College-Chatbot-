"""End-to-end settings persistence and RLS checks against the isolated test DB."""

from types import SimpleNamespace

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from app.database.session import AsyncSessionFactory, set_rls_context
from app.models.system_setting import SystemSetting
from app.models.user import User
from app.api.v1.super_admin import get_system_settings, update_system_settings
from app.schemas.super_admin import SystemSettingsUpdate
from tests.config import ASYNC_ADMIN_URL, SUPER_ADMIN_EMAIL, assert_disposable_loopback_target


@pytest.mark.asyncio
async def test_settings_persist_across_sessions_and_remain_super_admin_only():
    assert_disposable_loopback_target(ASYNC_ADMIN_URL, expected_user="postgres")
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    admin_id = None
    prior_row = None

    try:
        async with admin_engine.connect() as connection:
            admin_id = await connection.scalar(
                text("SELECT id FROM public.users WHERE lower(email) = lower(:email) AND role::text = 'SUPER_ADMIN' LIMIT 1"),
                {"email": SUPER_ADMIN_EMAIL},
            )
            prior_row = (
                await connection.execute(
                    text("SELECT value, updated_by, updated_at FROM public.system_settings WHERE key = 'global'")
                )
            ).mappings().one_or_none()
        if admin_id is None:
            pytest.skip("isolated test database has no Super Admin fixture")

        # No signed Super Admin context must not expose persisted settings.
        async with AsyncSessionFactory() as app_session:
            await set_rls_context(app_session, college_id=None, user_id=None, is_super_admin=False)
            hidden = await app_session.scalar(select(SystemSetting).where(SystemSetting.key == "global"))
            assert hidden is None
            await app_session.rollback()

        requested_language = "hi" if (prior_row is None or prior_row["value"].get("default_language", "en") != "hi") else "gu"
        async with AsyncSessionFactory() as app_session:
            await set_rls_context(app_session, college_id=None, user_id=admin_id, is_super_admin=True)
            admin = await app_session.get(User, admin_id)
            assert admin is not None and admin.role == "SUPER_ADMIN"
            await update_system_settings(
                SystemSettingsUpdate(default_language=requested_language), admin, app_session
            )
            await app_session.commit()

        # Read in a fresh connection to demonstrate database persistence.
        async with AsyncSessionFactory() as verification_session:
            await set_rls_context(verification_session, college_id=None, user_id=admin_id, is_super_admin=True)
            persisted = await get_system_settings(SimpleNamespace(), verification_session)
            assert persisted.data.default_language == requested_language
            await verification_session.rollback()
    finally:
        # Restore the disposable DB to its exact prior state, including the
        # absence of a row, so repeated test runs remain isolated.
        async with admin_engine.begin() as connection:
            if prior_row is None:
                await connection.execute(text("DELETE FROM public.system_settings WHERE key = 'global'"))
            else:
                await connection.execute(
                    text("UPDATE public.system_settings SET value=:value, updated_by=:updated_by, updated_at=:updated_at WHERE key='global'"),
                    {
                        "value": prior_row["value"],
                        "updated_by": prior_row["updated_by"],
                        "updated_at": prior_row["updated_at"],
                    },
                )
        await admin_engine.dispose()
