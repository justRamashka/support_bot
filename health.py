import asyncio
import time
from pathlib import Path

import aiomysql

from config import DB_HOST, DB_NAME, DB_PASSWORD, DB_PORT, DB_USER

POLL = Path("/tmp/last_poll")
WORKER = Path("/tmp/last_worker")


async def monitor_poll(make_request, bot, method):
    from aiogram.methods import GetUpdates

    result = await make_request(bot, method)
    if isinstance(method, GetUpdates):
        POLL.touch()
    return result


async def check():
    for marker, limit in ((POLL, 90), (WORKER, 300)):
        if not marker.exists() or time.time() - marker.stat().st_mtime > limit:
            raise SystemExit(f"Missing or stale {marker.name}")
    conn = await aiomysql.connect(host=DB_HOST, port=DB_PORT, user=DB_USER,
                                  password=DB_PASSWORD, db=DB_NAME, connect_timeout=5)
    try:
        async with conn.cursor() as cur:
            await cur.execute("SELECT 1")
    finally:
        conn.close()


if __name__ == "__main__":
    asyncio.run(check())
