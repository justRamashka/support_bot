import json

from database import retry_transaction

from aiogram.fsm.storage.base import BaseStorage, DefaultKeyBuilder


class MariaStorage(BaseStorage):
    """The application owns the pool. State and data can be updated independently."""

    def __init__(self, db):
        self.db = db
        self.keys = DefaultKeyBuilder(with_bot_id=True, with_destiny=True,
                                      with_business_connection_id=True)

    async def _read(self, key):
        async with self.db.cursor() as cur:
            await cur.execute("SELECT state, payload FROM bot_fsm WHERE session_id=%s",
                              (self.keys.build(key),))
            return await cur.fetchone() or {}

    @retry_transaction
    async def _store(self, key, column, value):
        session_id = self.keys.build(key)
        async with self.db.transaction() as cur:
            await cur.execute(
                f"INSERT INTO bot_fsm (session_id, {column}) VALUES (%s, %s) "
                f"ON DUPLICATE KEY UPDATE {column}=VALUES({column})", (session_id, value))
            if value is None:
                await cur.execute("DELETE FROM bot_fsm WHERE session_id=%s "
                                  "AND state IS NULL AND payload IS NULL", (session_id,))

    async def get_state(self, key):
        return (await self._read(key)).get("state")

    async def set_state(self, key, state=None):
        await self._store(key, "state", getattr(state, "state", state))

    async def get_data(self, key):
        return json.loads((await self._read(key)).get("payload") or "{}")

    async def set_data(self, key, data):
        await self._store(key, "payload", json.dumps(dict(data)) if data else None)

    async def close(self):
        pass
