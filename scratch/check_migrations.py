import asyncio
import os
import sys
sys.path.insert(0, os.path.abspath("."))
sys.path.insert(0, os.path.abspath("backend"))

from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy import text
from tests.config import ASYNC_ADMIN_URL

async def check():
    engine = create_async_engine(ASYNC_ADMIN_URL)
    async with engine.begin() as conn:
        res = await conn.execute(text(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'crawl_jobs'"
        ))
        cols = [r[0] for r in res.fetchall()]
        print("crawl_jobs columns:", cols)
        print("has initiated_by_user_id:", "initiated_by_user_id" in cols)

        # Check website_pages for stale columns (030)
        res_wp = await conn.execute(text(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'website_pages'"
        ))
        wp_cols = [r[0] for r in res_wp.fetchall()]
        print("website_pages columns:", wp_cols)
        print("has is_stale:", "is_stale" in wp_cols)

        # Check schema_migrations or alembic_version if any
        res_tables = await conn.execute(text(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
        ))
        tables = [r[0] for r in res_tables.fetchall()]
        print("Tables in public schema:", tables)

asyncio.run(check())
