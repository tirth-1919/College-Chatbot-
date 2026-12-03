"""Read-only onboarding retrieval and signed tenant-context checks."""

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import asyncpg
from sqlalchemy import text

from app.api.v1 import college_admin, colleges
from app.database.connection import async_engine
from app.database.session import AsyncSessionFactory
from app.database.session import set_rls_context
from app.repositories.registration_repository import (
    OnboardingProgressNotProvisionedError,
    RegistrationRepository,
)


AIT_COLLEGE_ID = uuid.UUID("11111111-1111-1111-1111-111111111111")
RCTI_COLLEGE_ID = uuid.UUID("22222222-2222-2222-2222-222222222222")


@pytest.mark.asyncio
async def test_onboarding_progress_read_does_not_insert_when_missing():
    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    session = MagicMock()
    session.execute = AsyncMock(return_value=result)
    session.flush = AsyncMock()

    progress = await RegistrationRepository(session).get_onboarding_progress(
        AIT_COLLEGE_ID
    )

    assert progress is None
    statement = session.execute.await_args.args[0]
    assert str(statement).lstrip().upper().startswith("SELECT")
    session.add.assert_not_called()
    session.flush.assert_not_awaited()


@pytest.mark.asyncio
async def test_write_does_not_create_unprovisioned_onboarding_progress():
    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    session = MagicMock()
    session.execute = AsyncMock(return_value=result)
    session.flush = AsyncMock()

    with pytest.raises(OnboardingProgressNotProvisionedError):
        await RegistrationRepository(session).update_onboarding_progress(
            AIT_COLLEGE_ID,
            current_step=2,
        )

    session.add.assert_not_called()
    session.flush.assert_not_awaited()


@pytest.mark.asyncio
async def test_authorized_provisioning_creates_initial_progress():
    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    session = MagicMock()
    session.execute = AsyncMock(return_value=result)
    session.flush = AsyncMock()

    progress = await RegistrationRepository(session).provision_onboarding_progress(
        AIT_COLLEGE_ID,
        is_approved=True,
        admin_assigned=False,
        step_data={"college_name": "AIT"},
    )

    assert progress.college_id == AIT_COLLEGE_ID
    assert progress.is_approved is True
    assert progress.admin_assigned is False
    assert progress.step_data == {"college_name": "AIT"}
    session.add.assert_called_once_with(progress)
    session.flush.assert_awaited_once()


@pytest.mark.asyncio
async def test_onboarding_get_returns_empty_defaults_without_writing():
    session = MagicMock()
    session.add = MagicMock()
    context = SimpleNamespace(
        college=SimpleNamespace(
            id=AIT_COLLEGE_ID,
            name="AIT",
            slug="ait",
            status="APPROVED",
        ),
        session=session,
    )

    with patch.object(college_admin, "RegistrationRepository") as repo_class:
        repo_class.return_value.get_onboarding_progress = AsyncMock(
            return_value=None
        )
        response = await college_admin.get_onboarding_progress(context)

    assert response.success
    assert response.data is not None
    assert response.data.id is None
    assert response.data.college_id == AIT_COLLEGE_ID
    assert response.data.college_name == "AIT"
    assert response.data.college_slug == "ait"
    assert response.data.current_step == 1
    assert response.data.is_approved is True
    assert response.data.admin_assigned is False
    assert response.data.step_data == {}
    session.add.assert_not_called()


@pytest.mark.asyncio
async def test_approved_college_creation_provisions_onboarding_progress():
    session = MagicMock()
    request = SimpleNamespace(
        name="AIT",
        slug="ait",
        official_domain="ait.example",
        logo_url=None,
        contact_email="admin@ait.example",
        contact_phone=None,
    )
    current_user = SimpleNamespace(role="SUPER_ADMIN")

    def persist_college(item):
        item.created_at = datetime.now(timezone.utc)
        item.updated_at = item.created_at
        return item

    with (
        patch.object(colleges, "CollegeRepository") as college_repo,
        patch.object(colleges, "RegistrationRepository") as registration_repo,
    ):
        college_repo.return_value.get_by_slug = AsyncMock(return_value=None)
        college_repo.return_value.create = AsyncMock(side_effect=persist_college)
        registration_repo.return_value.provision_onboarding_progress = AsyncMock()

        await colleges.create_college(request, current_user, session)

    created_college_id = college_repo.return_value.create.await_args.args[0].id
    registration_repo.return_value.provision_onboarding_progress.assert_awaited_once_with(
        created_college_id,
        is_approved=True,
        admin_assigned=False,
        step_data={"college_name": "AIT", "domain": "ait.example"},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("college_id", [AIT_COLLEGE_ID, RCTI_COLLEGE_ID])
async def test_application_session_resolves_valid_tenant_context(college_id):
    previous_echo = async_engine.sync_engine.echo
    async_engine.sync_engine.echo = False
    try:
        from app.rls_context_diagnostic import verify_rls_context

        valid, resolved_tenant_id = await verify_rls_context(college_id)
    finally:
        async_engine.sync_engine.echo = previous_echo

    assert valid is True
    assert resolved_tenant_id == college_id


@pytest.mark.asyncio
@pytest.mark.parametrize("set_unverified_tenant", [False, True])
async def test_missing_or_invalid_context_resolves_no_tenant(set_unverified_tenant):
    previous_echo = async_engine.sync_engine.echo
    async_engine.sync_engine.echo = False
    try:
        async with AsyncSessionFactory() as session:
            try:
                if set_unverified_tenant:
                    await session.execute(
                        text(
                            "SELECT set_config("
                            "'app.current_college_id', :college_id, true)"
                        ),
                        {"college_id": str(AIT_COLLEGE_ID)},
                    )
                resolved_tenant_id = await session.scalar(
                    text("SELECT public.current_app_tenant()")
                )
            finally:
                await session.rollback()
    finally:
        async_engine.sync_engine.echo = previous_echo

    assert resolved_tenant_id is None


@pytest.mark.asyncio
async def test_ait_context_does_not_resolve_as_rcti():
    previous_echo = async_engine.sync_engine.echo
    async_engine.sync_engine.echo = False
    try:
        async with AsyncSessionFactory() as session:
            try:
                await set_rls_context(
                    session,
                    college_id=AIT_COLLEGE_ID,
                    user_id=uuid.uuid4(),
                    is_super_admin=False,
                )
                resolved_tenant_id = await session.scalar(
                    text("SELECT public.current_app_tenant()")
                )
            finally:
                await session.rollback()
    finally:
        async_engine.sync_engine.echo = previous_echo

    assert resolved_tenant_id == AIT_COLLEGE_ID
    assert resolved_tenant_id != RCTI_COLLEGE_ID


@pytest.mark.parametrize(
    ("valid", "tenant_id", "expected_output", "expected_exit_code"),
    [
        (True, AIT_COLLEGE_ID, f"VALID tenant_id={AIT_COLLEGE_ID}\n", 0),
        (False, None, "INVALID tenant_id=null\n", 1),
    ],
)
def test_diagnostic_outputs_only_status_and_resolved_tenant(
    valid, tenant_id, expected_output, expected_exit_code, capsys
):
    from app import rls_context_diagnostic

    with patch.object(
        rls_context_diagnostic,
        "verify_rls_context",
        new=AsyncMock(return_value=(valid, tenant_id)),
        create=True,
    ):
        exit_code = rls_context_diagnostic.main(["--college-id", str(AIT_COLLEGE_ID)])

    assert capsys.readouterr().out == expected_output
    assert exit_code == expected_exit_code


def test_diagnostic_sanitizes_database_connection_failures(capsys):
    from app import rls_context_diagnostic

    with patch.object(
        rls_context_diagnostic,
        "verify_rls_context",
        new=AsyncMock(
            side_effect=asyncpg.exceptions.InvalidPasswordError(
                "authentication failure"
            )
        ),
        create=True,
    ):
        exit_code = rls_context_diagnostic.main(
            ["--college-id", str(AIT_COLLEGE_ID)]
        )

    assert capsys.readouterr().out == "INVALID tenant_id=null\n"
    assert exit_code == 2
