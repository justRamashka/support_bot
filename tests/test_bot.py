import asyncio
import os
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pymysql
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.fsm.storage.base import StorageKey
from aiogram.types import Message, Update

import main
from config import DB_HOST
from database import Database, retry_transaction
from delivery import register_items, forward_items
from handlers.user_tickets import deliver_to_support
from storage import MariaStorage
from utils import AlbumMiddleware, retry_tg_call


def photo(n):
    return Message.model_validate(dict(
        message_id=n, date=1, chat=dict(id=42, type="private"),
        from_user=dict(id=42, is_bot=False, first_name="Test"),
        media_group_id="album", caption=f"photo {n}",
        photo=[dict(file_id=str(n), file_unique_id=str(n), width=10, height=10)]))


class Checks(unittest.IsolatedAsyncioTestCase):
    async def test_deadlock_replays_operation(self):
        operation = AsyncMock(side_effect=[pymysql.err.OperationalError(1213, "deadlock"), 7])
        operation.__name__ = "test"
        self.assertEqual(await retry_transaction(operation)(), 7)
        self.assertEqual(operation.await_count, 2)

    async def test_permanent_error(self):
        operation = AsyncMock(side_effect=pymysql.err.OperationalError(1045, "denied"))
        with self.assertRaises(pymysql.err.OperationalError):
            await retry_transaction(operation)()
        self.assertEqual(operation.await_count, 1)

    async def test_network_retry(self):
        send = AsyncMock(side_effect=[TelegramNetworkError(method=None, message="timeout"), 9])
        self.assertEqual(await retry_tg_call(send, base_delay=0), 9)

    async def test_delivery_warning(self):
        bot, db = AsyncMock(), AsyncMock()
        db.register_message.return_value = 10
        bot.copy_message.side_effect = TelegramBadRequest(method=None, message="invalid")
        with patch.object(Message, "answer", new_callable=AsyncMock) as answer:
            result = await deliver_to_support(bot, db, photo(1), None, {"lang": "en"},
                                              {"ticket_id": 1, "topic_id": 5})
        self.assertFalse(result)
        self.assertIn("resend", answer.await_args.args[0])
        db.update_message.assert_not_called()
        db.add_log.assert_awaited_once()

    async def test_album_order(self):
        middleware, handler = AlbumMiddleware(.01), AsyncMock()
        await asyncio.gather(*(middleware(handler, Update(update_id=i, message=photo(i)), {})
                               for i in [3, 1, 2]))
        handler.assert_awaited_once()
        self.assertEqual([m.message_id for m in handler.await_args.args[1]["album"]], [1, 2, 3])


@unittest.skipUnless(os.getenv("TEST_ISOLATED") == "1" and DB_HOST == "testdb",
                     "Requires disposable MariaDB")
class Integration(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = Database()
        await self.db.connect()
        self.addAsyncCleanup(self.db.close)
        await self.db.register_user(42, "en", "Test", "Person")
        self.ticket = await self.db.create_ticket(42)
        self.addAsyncCleanup(self.db.change_ticket_state, self.ticket, "archived")

    async def test_dispatcher_album_and_replay(self):
        from aiogram import Bot
        from aiogram.client.session.aiohttp import AiohttpSession
        from delivery import skip_delivered

        bot = Bot("100:dummy", session=AiohttpSession())
        self.addAsyncCleanup(bot.session.close)
        dp = main.Dispatcher(storage=MariaStorage(self.db),
                             events_isolation=main.SimpleEventIsolation(), disable_fsm=True)
        dp.update.outer_middleware(AlbumMiddleware(.02))
        dp.update.outer_middleware(dp.fsm)
        dp.message.outer_middleware(skip_delivered)
        received = []

        @dp.message()
        async def collect(message, album, state):
            received.append([m.message_id for m in album])
            await state.set_state("composing")

        updates = [Update(update_id=i, message=photo(i)) for i in [51, 52]]
        await asyncio.gather(*(dp.feed_update(bot, u, db=self.db) for u in updates))
        self.assertEqual(received, [[51, 52]])
        for i in (51, 52):
            await self.db.register_message(self.ticket, 42, "to_support", "photo",
                                           user_chat_msg_id=i, topic_msg_id=i + 5, status="delivered")
        await asyncio.gather(*(dp.feed_update(bot, u, db=self.db) for u in updates))
        self.assertEqual(len(received), 1)

    async def test_assignment(self):
        results = await asyncio.gather(*(self.db.assign_ticket(self.ticket, i) for i in (1, 2)))
        self.assertEqual(sum(results), 1)
        ticket = await self.db.get_ticket(self.ticket)
        self.assertEqual(ticket["support_assignee_nickname"], results.index(True) + 1)

    async def test_expiry(self):
        change = self.db.change_ticket_state
        await change(self.ticket, "waiting_for_user")
        cutoff = datetime.now(timezone.utc) - timedelta(days=1)
        self.assertFalse(await change(self.ticket, "resolved", expected_state="waiting_for_user",
                                      older_than=cutoff))
        await change(self.ticket, "open")
        self.assertFalse(await change(self.ticket, "resolved", expected_state="waiting_for_user"))
        self.assertEqual((await self.db.get_ticket(self.ticket))["state"], "open")

    async def test_state_persistence(self):
        key = StorageKey(bot_id=1, chat_id=42, user_id=42)
        storage = MariaStorage(self.db)
        await storage.set_state(key, "draft")
        await storage.update_data(key, {"lang": "sk"})
        other = MariaStorage(self.db)
        self.assertEqual(await other.get_state(key), "draft")
        self.assertEqual(await other.get_data(key), {"lang": "sk"})
        await other.set_state(key, None)
        await other.set_data(key, {})
        self.assertIsNone(await storage.get_state(key))

    async def test_album_links(self):
        for start, to_support in [(10, True), (30, False)]:
            items = [photo(start), photo(start + 1)]
            ids = await register_items(self.db, self.ticket, 42, items,
                                       to_support=to_support, actor_id=42)
            bot = AsyncMock()
            bot.send_media_group.return_value = [SimpleNamespace(message_id=i + 5)
                                                 for i in (start, start + 1)]
            await forward_items(bot, self.db, items, ids, 42, topic_id=5 if to_support else None)
            for i, record in enumerate(ids):
                row = await self.db.get_message(record)
                self.assertEqual(row["topic_msg_id"], start + i + (5 if to_support else 0))
                self.assertEqual(row["user_chat_msg_id"], start + i + (0 if to_support else 5))
                self.assertEqual(row["status"], "delivered")

    async def test_health(self):
        import health
        from aiogram.methods import GetUpdates
        await health.monitor_poll(AsyncMock(return_value=[]), None, GetUpdates())
        health.WORKER.touch()
        await health.check()
        os.utime(health.POLL, (1, 1))
        with self.assertRaises(SystemExit):
            await health.check()

    async def test_reopened_topic_not_deleted(self):
        import tasks
        await self.db.change_ticket_state(self.ticket, "resolved")
        candidate = await self.db.get_ticket(self.ticket)
        candidate["topic_id"] = 33
        await self.db.change_ticket_state(self.ticket, "open")
        bot = AsyncMock()
        with patch.object(self.db, "list_stale_tickets", side_effect=[[], [candidate]]):
            await tasks.process_stale_tickets(bot, self.db)
        bot.delete_forum_topic.assert_not_called()
        self.assertEqual((await self.db.get_ticket(self.ticket))["state"], "open")

    async def test_topic_retry_after_failure(self):
        import tasks
        await self.db.set_topic(self.ticket, 123, 456)
        await self.db.change_ticket_state(self.ticket, "archived")
        bot = AsyncMock()
        bot.delete_forum_topic.side_effect = [
            TelegramBadRequest(method=None, message="Bad Request: not enough rights"),
            TelegramBadRequest(method=None, message="Bad Request: TOPIC_ID_INVALID"),
            TelegramNetworkError(method=None, message="Timeout"),
            True,
        ]
        for attempt in range(4):
            await tasks.process_stale_tickets(bot, self.db)
            row = await self.db.get_ticket(self.ticket)
            self.assertEqual(row["topic_id"], 123 if attempt < 3 else None)
            self.assertEqual(row["card_message_id"], 456 if attempt < 3 else None)
            async with self.db.cursor() as cur:
                await cur.execute("SELECT COUNT(*) AS n FROM logs WHERE ticket_id=%s "
                                  "AND action='topic_deleted'", (self.ticket,))
                self.assertEqual((await cur.fetchone())["n"], int(attempt == 3))

    async def test_already_deleted_topic(self):
        import tasks
        await self.db.set_topic(self.ticket, 123, 456)
        await self.db.change_ticket_state(self.ticket, "archived")
        bot = AsyncMock()
        bot.delete_forum_topic.side_effect = TelegramBadRequest(
            method=None, message="Bad Request: message thread not found")
        await tasks.process_stale_tickets(bot, self.db)
        self.assertIsNone((await self.db.get_ticket(self.ticket))["topic_id"])

    async def test_stale_cleanup_keeps_new_topic(self):
        await self.db.set_topic(self.ticket, 124, 456)
        self.addAsyncCleanup(self.db.clear_ticket_topic, self.ticket, 124, 42, "test_cleanup")
        await self.db.change_ticket_state(self.ticket, "archived")
        await self.db.clear_ticket_topic(self.ticket, 123, 42, "stale")
        self.assertEqual((await self.db.get_ticket(self.ticket))["topic_id"], 124)
