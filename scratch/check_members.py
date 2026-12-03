import asyncio
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy import text
from tests.config import ASYNC_ADMIN_URL

async def run():
    engine = create_async_engine(ASYNC_ADMIN_URL)
    async with engine.begin() as conn:
        res = await conn.execute(text("SELECT * FROM college_memberships"))
        for r in res.fetchall():
            print(dict(r._mapping))

asyncio.run(run())
