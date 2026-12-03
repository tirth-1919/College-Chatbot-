"""Secret-safe check of the backend's signed tenant context against PostgreSQL."""

import argparse
import asyncio
import logging
import sys
import uuid
from typing import Optional, Tuple

import asyncpg
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError


async def verify_rls_context(
    college_id: uuid.UUID,
) -> Tuple[bool, Optional[uuid.UUID]]:
    """Verify a signed tenant context through the application-role session."""
    from app.database.session import AsyncSessionFactory, set_rls_context

    async with AsyncSessionFactory() as session:
        try:
            await set_rls_context(
                session,
                college_id=college_id,
                user_id=None,
                is_super_admin=False,
            )
            result = await session.execute(
                text("SELECT public.current_app_tenant()")
            )
            resolved_tenant_id = result.scalar_one_or_none()
            return resolved_tenant_id == college_id, resolved_tenant_id
        finally:
            await session.rollback()


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--college-id",
        required=True,
        type=uuid.UUID,
        help="Tenant UUID to sign and verify using the application database session.",
    )
    args = parser.parse_args(argv)

    previous_logging_disable = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    async_engine = None
    previous_echo = None
    diagnostic_unavailable = False
    try:
        from app.database.connection import async_engine as application_engine

        async_engine = application_engine
        previous_echo = async_engine.sync_engine.echo
        async_engine.sync_engine.echo = False
        valid, tenant_id = asyncio.run(verify_rls_context(args.college_id))
    except (
        RuntimeError,
        SQLAlchemyError,
        asyncpg.PostgresError,
        OSError,
        TimeoutError,
        SystemExit,
    ):
        valid, tenant_id = False, None
        diagnostic_unavailable = True
    finally:
        if async_engine is not None and previous_echo is not None:
            async_engine.sync_engine.echo = previous_echo
        logging.disable(previous_logging_disable)

    print(f"{'VALID' if valid else 'INVALID'} tenant_id={tenant_id or 'null'}")
    if diagnostic_unavailable:
        return 2
    return 0 if valid else 1


if __name__ == "__main__":
    sys.exit(main())
