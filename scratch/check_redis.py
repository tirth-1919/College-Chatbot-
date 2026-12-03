import asyncio, os, sys
import redis.asyncio as r

async def main():
    url = os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0")
    print("REDIS_URL =", url)
    try:
        client = r.from_url(url, socket_timeout=2.0)
        print("PING ->", await client.ping())
        await client.aclose()
    except Exception as e:
        print("FAILED:", type(e).__name__, e)
        sys.exit(1)

asyncio.run(main())
