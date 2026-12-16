import asyncio
import json
import logging
from functools import wraps
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

import aiomysql
import pymysql

from config import DB_HOST, DB_NAME, DB_PASSWORD, DB_PORT, DB_USER, SUPPORT_GROUP_ID
from utils import is_valid_name

PERMANENT_BAN_UNTIL = datetime(9999, 12, 31, 23, 59, 59)
ACTIVE_TICKET_STATES = ("new", "open", "waiting_for_user")
CLOSED_TICKET_STATES = ("resolved", "archived")
RETRYABLE_MYSQL_ERRORS = {1020, 1213}  # Record changed since last read / Deadlock

def _utc_now() -> datetime:
    """Повертає поточний UTC-час без tzinfo для стовпців DATETIME у MariaDB."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _to_naive_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def retry_transaction(operation):
    """Replay the entire database-only operation after a rolled-back deadlock."""
    @wraps(operation)
    async def run(*args, **kwargs):
        for attempt in range(3):
            try:
                return await operation(*args, **kwargs)
            except pymysql.err.OperationalError as exc:
                if not exc.args or exc.args[0] not in RETRYABLE_MYSQL_ERRORS or attempt == 2:
                    raise
                logging.warning("Retrying %s after SQL error %s", operation.__name__, exc.args[0])
                await asyncio.sleep(.05 * (attempt + 1))
    return run


class Database:
    def __init__(self) -> None:
        self.pool: aiomysql.Pool | None = None

    async def connect(self) -> None:
        self.pool = await aiomysql.create_pool(
            host=DB_HOST,
            port=DB_PORT,
            user=DB_USER,
            password=DB_PASSWORD,
            db=DB_NAME,
            charset="utf8mb4",
            autocommit=False,
            minsize=1,
            maxsize=10,
            cursorclass=aiomysql.DictCursor,
        )
        async with self.transaction() as cur:
            await cur.execute("""
                CREATE TABLE IF NOT EXISTS bot_fsm (
                    session_id VARCHAR(255) PRIMARY KEY,
                    state VARCHAR(255) NULL,
                    payload JSON NULL
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin
            """)
            await cur.execute(
                """
                CREATE TABLE IF NOT EXISTS ticket_history_previews (
                    preview_id INT AUTO_INCREMENT PRIMARY KEY,
                    ticket_id INT NOT NULL,
                    topic_id BIGINT NOT NULL,
                    created_by BIGINT NULL,
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    expires_at DATETIME NOT NULL,
                    INDEX idx_history_previews_expires (expires_at),
                    INDEX idx_history_previews_ticket (ticket_id),
                    CONSTRAINT fk_history_previews_ticket
                        FOREIGN KEY (ticket_id) REFERENCES tickets(ticket_id)
                        ON UPDATE RESTRICT ON DELETE CASCADE
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                """
            )

    async def close(self) -> None:
        if self.pool is not None:
            self.pool.close()
            await self.pool.wait_closed()

    @asynccontextmanager
    async def transaction(self):
        async with self.pool.acquire() as conn:
            await conn.begin()
            try:
                async with conn.cursor() as cur:
                    yield cur
                await conn.commit()
            except BaseException:
                await conn.rollback()
                raise

    @asynccontextmanager
    async def cursor(self):
        async with self.pool.acquire() as conn:
            try:
                async with conn.cursor() as cur:
                    yield cur
            finally:
                await conn.rollback()

    # =====================================================================
    # ВНУТРІШНІЙ АУДИТ-ЛОГ (ВИКЛИКАЄТЬСЯ ВСЕРЕДИНІ ТРАНЗАКЦІЇ)
    # =====================================================================
    async def _insert_log(
        self,
        cur: aiomysql.DictCursor,
        actor_type: str,
        action: str,
        actor_tg_id: int | None = None,
        ticket_id: int | None = None,
        message_id: int | None = None,
        target_user_id: int | None = None,
        details: dict[str, Any] | None = None,
        level: str = "info",
    ) -> int:
        details_json = json.dumps(details, ensure_ascii=False, default=str) if details is not None else None
        await cur.execute(
            """
            INSERT INTO logs (
                created_at, level, actor_type, actor_tg_id,
                action, ticket_id, message_id, target_user_id, details
            )
            VALUES (UTC_TIMESTAMP(3), %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                level,
                actor_type,
                actor_tg_id,
                action,
                ticket_id,
                message_id,
                target_user_id,
                details_json,
            ),
        )
        return cur.lastrowid

    # =====================================================================
    # USERS
    # =====================================================================
    # Додайте в секцію USERS класу Database:
    @retry_transaction
    async def set_user_unreachable(
        self,
        tg_id: int,
        unreachable: bool,
        ticket_id: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        now = _utc_now() if unreachable else None
        async with self.transaction() as cur:
            await cur.execute(
                "SELECT unreachable_at FROM users WHERE tg_id = %s FOR UPDATE",
                (tg_id,),
            )
            row = await cur.fetchone()
            if not row:
                return

            was_unreachable = row["unreachable_at"] is not None
            await cur.execute(
                "UPDATE users SET unreachable_at = %s WHERE tg_id = %s",
                (now, tg_id),
            )

            if unreachable and not was_unreachable:
                await self._insert_log(
                    cur,
                    actor_type="system",
                    action="user_blocked_bot",
                    ticket_id=ticket_id,
                    target_user_id=tg_id,
                    details=details,
                    level="warning",
                )
            elif not unreachable and was_unreachable:
                await self._insert_log(
                    cur,
                    actor_type="user",
                    actor_tg_id=tg_id,
                    action="user_unblocked_bot",
                    ticket_id=ticket_id,
                    target_user_id=tg_id,
                )

    # Оновіть set_topic у секції TICKETS, щоб підтримувати перестворення топіка:
    @retry_transaction
    async def set_topic(
        self,
        ticket_id: int,
        topic_id: int,
        card_message_id: int | None = None,
        recreated: bool = False,
    ) -> None:
        async with self.transaction() as cur:
            await cur.execute(
                """
                UPDATE tickets
                SET topic_id = %s, card_message_id = %s
                WHERE ticket_id = %s
                """,
                (topic_id, card_message_id, ticket_id),
            )
            await self._insert_log(
                cur,
                actor_type="system",
                action="topic_recreated" if recreated else "topic_created",
                ticket_id=ticket_id,
                details={"topic_id": topic_id, "card_message_id": card_message_id},
            )
    async def get_user(self, tg_id: int) -> dict[str, Any] | None:
        async with self.cursor() as cur:
            await cur.execute("SELECT * FROM users WHERE tg_id = %s", (tg_id,))
            return await cur.fetchone()

    async def is_registered(self, tg_id: int) -> bool:
        user = await self.get_user(tg_id)
        if not user or user["registered_at"] is None:
            return False
        first_name = user.get("first_name") or ""
        last_name = user.get("last_name") or ""
        return is_valid_name(first_name) and is_valid_name(last_name)

    @retry_transaction
    async def register_user(
        self,
        tg_id: int,
        lang: str,
        first_name: str,
        last_name: str,
    ) -> None:
        now = _utc_now()
        async with self.transaction() as cur:
            await cur.execute(
                """
                INSERT INTO users (tg_id, created_at, lang, first_name, last_name, registered_at)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE
                    lang = VALUES(lang),
                    first_name = VALUES(first_name),
                    last_name = VALUES(last_name),
                    registered_at = VALUES(registered_at)
                """,
                (tg_id, now, lang, first_name, last_name, now),
            )
            await self._insert_log(
                cur,
                actor_type="user",
                actor_tg_id=tg_id,
                action="user_registered",
                target_user_id=tg_id,
                details={"lang": lang, "first_name": first_name, "last_name": last_name},
            )

    @retry_transaction
    async def update_user(
        self,
        tg_id: int,
        actor_type: str = "user",
        actor_tg_id: int | None = None,
        **fields: Any,
    ) -> None:
        allowed = {"lang", "first_name", "last_name", "registered_at"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return

        async with self.transaction() as cur:
            await cur.execute("SELECT * FROM users WHERE tg_id = %s FOR UPDATE", (tg_id,))
            old_user = await cur.fetchone()
            if not old_user:
                return

            set_clause = ", ".join(f"{col} = %s" for col in updates)
            values = list(updates.values()) + [tg_id]
            await cur.execute(f"UPDATE users SET {set_clause} WHERE tg_id = %s", values)

            if set(updates.keys()) == {"lang"}:
                action = "lang_changed"
            elif "first_name" in updates or "last_name" in updates:
                action = "name_changed"
            else:
                action = "user_updated"

            old_snapshot = {k: old_user.get(k) for k in updates}
            await self._insert_log(
                cur,
                actor_type=actor_type,
                actor_tg_id=actor_tg_id if actor_tg_id is not None else tg_id,
                action=action,
                target_user_id=tg_id,
                details={"old": old_snapshot, "new": updates},
            )

    @retry_transaction
    async def block_user(
        self,
        tg_id: int,
        until: datetime | None,
        reason: str | None,
        actor_tg_id: int | None = None,
    ) -> None:
        ban_until = PERMANENT_BAN_UNTIL if until is None else _to_naive_utc(until)
        async with self.transaction() as cur:
            await cur.execute(
                "UPDATE users SET ban_until = %s, ban_reason = %s WHERE tg_id = %s",
                (ban_until, reason, tg_id),
            )
            await self._insert_log(
                cur,
                actor_type="support",
                actor_tg_id=actor_tg_id,
                action="user_banned",
                target_user_id=tg_id,
                details={
                    "permanent": until is None,
                    "ban_until": ban_until.isoformat() if ban_until else None,
                    "reason": reason,
                },
                level="warning",
            )

    @retry_transaction
    async def unblock_user(self, tg_id: int, actor_tg_id: int | None = None) -> None:
        async with self.transaction() as cur:
            await cur.execute(
                "UPDATE users SET ban_until = NULL, ban_reason = NULL WHERE tg_id = %s",
                (tg_id,),
            )
            await self._insert_log(
                cur,
                actor_type="support",
                actor_tg_id=actor_tg_id,
                action="user_unbanned",
                target_user_id=tg_id,
            )

    async def is_blocked(self, tg_id: int) -> bool:
        user = await self.get_user(tg_id)
        if not user or user["ban_until"] is None:
            return False
        return user["ban_until"] > _utc_now()

    @retry_transaction
    async def remove_user(self, tg_id: int, actor_tg_id: int | None = None) -> None:
        """Анонімізує профіль (очищає ім'я), зберігаючи історію тікетів."""
        async with self.transaction() as cur:
            await cur.execute(
                """
                UPDATE users
                SET first_name = NULL, last_name = NULL, registered_at = NULL
                WHERE tg_id = %s
                """,
                (tg_id,),
            )
            await self._insert_log(
                cur,
                actor_type="support" if actor_tg_id else "system",
                actor_tg_id=actor_tg_id,
                action="user_removed",
                target_user_id=tg_id,
                level="warning",
            )

    # =====================================================================
    # TICKETS
    # =====================================================================
    @retry_transaction
    async def create_ticket(self, user_id: int) -> int:
        now = _utc_now()
        async with self.transaction() as cur:
            try:
                await cur.execute(
                    """
                    INSERT INTO tickets (user_id, state, created_at, last_state_modification)
                    VALUES (%s, 'new', %s, %s)
                    """,
                    (user_id, now, now),
                )
            except aiomysql.IntegrityError as exc:
                # Унікальний generated column active_key гарантує 1 активний тікет на юзера
                raise ValueError(f"User {user_id} already has an active ticket") from exc

            ticket_id = cur.lastrowid
            await self._insert_log(
                cur,
                actor_type="user",
                actor_tg_id=user_id,
                action="ticket_created",
                ticket_id=ticket_id,
                target_user_id=user_id,
                details={"state": "new"},
            )
            return ticket_id

    async def get_ticket(self, ticket_id: int) -> dict[str, Any] | None:
        async with self.cursor() as cur:
            await cur.execute("SELECT * FROM tickets WHERE ticket_id = %s", (ticket_id,))
            return await cur.fetchone()

    async def get_active_ticket(self, user_id: int) -> dict[str, Any] | None:
        async with self.cursor() as cur:
            await cur.execute("SELECT * FROM tickets WHERE active_key = %s", (user_id,))
            return await cur.fetchone()

    async def get_last_ticket(self, user_id: int) -> dict[str, Any] | None:
        async with self.cursor() as cur:
            await cur.execute(
                "SELECT * FROM tickets WHERE user_id = %s ORDER BY ticket_id DESC LIMIT 1",
                (user_id,),
            )
            return await cur.fetchone()

    async def list_user_tickets(self, user_id: int) -> list[dict[str, Any]]:
        async with self.cursor() as cur:
            await cur.execute(
                "SELECT * FROM tickets WHERE user_id = %s ORDER BY ticket_id DESC",
                (user_id,),
            )
            return await cur.fetchall()

    async def get_ticket_by_topic(self, topic_id: int) -> dict[str, Any] | None:
        async with self.cursor() as cur:
            await cur.execute("SELECT * FROM tickets WHERE topic_id = %s", (topic_id,))
            return await cur.fetchone()

    @retry_transaction
    async def change_ticket_state(
        self,
        ticket_id: int,
        state: str,
        actor_type: str = "support",
        actor_tg_id: int | None = None,
        *,
        expected_state: str | None = None,
        older_than: datetime | None = None,
    ) -> bool:
        now = _utc_now()
        async with self.transaction() as cur:
            await cur.execute(
                "SELECT user_id, state, last_state_modification FROM tickets WHERE ticket_id = %s FOR UPDATE",
                (ticket_id,),
            )
            row = await cur.fetchone()
            if not row or (expected_state and row["state"] != expected_state):
                return False
            if older_than and row["last_state_modification"] >= _to_naive_utc(older_than):
                return False

            old_state = row["state"]
            await cur.execute(
                """
                UPDATE tickets
                SET state = %s, last_state_modification = %s
                WHERE ticket_id = %s
                """,
                (state, now, ticket_id),
            )

            if state in CLOSED_TICKET_STATES and old_state not in CLOSED_TICKET_STATES:
                action = "ticket_auto_closed" if actor_type == "system" else "ticket_closed"
            elif state in ACTIVE_TICKET_STATES and old_state in CLOSED_TICKET_STATES:
                action = "ticket_reopened"
            else:
                action = "ticket_state_changed"

            await self._insert_log(
                cur,
                actor_type=actor_type,
                actor_tg_id=actor_tg_id,
                action=action,
                ticket_id=ticket_id,
                target_user_id=row["user_id"],
                details={"old_state": old_state, "new_state": state},
            )
            return True

    @retry_transaction
    async def assign_ticket(self, ticket_id: int, support_id: int) -> bool:
        now = _utc_now()
        async with self.transaction() as cur:
            await cur.execute(
                "SELECT user_id, state, support_assignee_nickname FROM tickets WHERE ticket_id = %s FOR UPDATE",
                (ticket_id,),
            )
            row = await cur.fetchone()
            if (not row or row["support_assignee_nickname"] is not None
                    or row["state"] not in ACTIVE_TICKET_STATES):
                return False

            old_state = row["state"]
            new_state = "open" if old_state == "new" else old_state

            await cur.execute(
                """
                UPDATE tickets
                SET support_assignee_nickname = %s,
                    state = %s,
                    last_state_modification = %s
                WHERE ticket_id = %s
                """,
                (support_id, new_state, now, ticket_id),
            )
            await self._insert_log(
                cur,
                actor_type="support",
                actor_tg_id=support_id,
                action="ticket_taken",
                ticket_id=ticket_id,
                target_user_id=row["user_id"],
                details={
                    "assignee_id": support_id,
                    "old_state": old_state,
                    "new_state": new_state,
                },
            )
            return True

    @retry_transaction
    async def unassign_ticket(self, ticket_id: int, actor_tg_id: int | None = None) -> None:
        now = _utc_now()
        async with self.transaction() as cur:
            await cur.execute(
                """
                UPDATE tickets
                SET support_assignee_nickname = NULL, last_state_modification = %s
                WHERE ticket_id = %s
                """,
                (now, ticket_id),
            )
            await self._insert_log(
                cur,
                actor_type="support",
                actor_tg_id=actor_tg_id,
                action="ticket_given",
                ticket_id=ticket_id,
            )

    @retry_transaction
    async def add_message_to_ticket(self, ticket_id: int, message_id: int) -> None:
        now = _utc_now()
        async with self.transaction() as cur:
            await cur.execute(
                "UPDATE messages SET ticket_id = %s WHERE message_id = %s",
                (ticket_id, message_id),
            )
            await cur.execute(
                "UPDATE tickets SET last_state_modification = %s WHERE ticket_id = %s",
                (now, ticket_id),
            )

    async def list_stale_tickets(self, state: str, older_than: datetime) -> list[dict[str, Any]]:
        cutoff = _to_naive_utc(older_than)
        async with self.cursor() as cur:
            await cur.execute(
                """
                SELECT * FROM tickets
                WHERE state = %s AND last_state_modification < %s
                ORDER BY last_state_modification ASC
                """,
                (state, cutoff),
            )
            return await cur.fetchall()

    @retry_transaction
    async def set_autoreply_sent(self, ticket_id: int) -> None:
        now = _utc_now()
        async with self.transaction() as cur:
            await cur.execute(
                "UPDATE tickets SET last_autoreply_at = %s WHERE ticket_id = %s",
                (now, ticket_id),
            )
            await self._insert_log(
                cur,
                actor_type="system",
                action="autoreply_sent",
                ticket_id=ticket_id,
            )

    @retry_transaction
    async def set_alert_message(self, ticket_id: int, alert_message_id: int | None) -> None:
        async with self.transaction() as cur:
            await cur.execute(
                "UPDATE tickets SET alert_message_id = %s WHERE ticket_id = %s",
                (alert_message_id, ticket_id),
            )
    # =====================================================================
    # MESSAGES & ATTACHMENTS
    # =====================================================================
    @retry_transaction
    async def mark_ticket_messages_seen(self, ticket_id: int) -> list[dict[str, Any]]:
        """
        Переводить усі доставлені повідомлення користувача у статус 'seen'
        та повертає їх список для встановлення реакції 👀.
        """
        async with self.transaction() as cur:
            await cur.execute(
                """
                SELECT message_id, user_id, user_chat_msg_id
                FROM messages
                WHERE ticket_id = %s
                  AND direction = 'to_support'
                  AND status = 'delivered'
                  AND deleted_at IS NULL
                """,
                (ticket_id,),
            )
            rows = await cur.fetchall()
            if rows:
                await cur.execute(
                    """
                    UPDATE messages
                    SET status = 'seen'
                    WHERE ticket_id = %s
                      AND direction = 'to_support'
                      AND status = 'delivered'
                      AND deleted_at IS NULL
                    """,
                    (ticket_id,),
                )
            return rows

    @retry_transaction
    async def mark_ticket_messages_answered(self, ticket_id: int) -> None:
        """Переводить повідомлення користувача у статус 'answered' після відповіді сапорту."""
        async with self.transaction() as cur:
            await cur.execute(
                """
                UPDATE messages
                SET status = 'answered'
                WHERE ticket_id = %s
                  AND direction = 'to_support'
                  AND status IN ('delivered', 'seen')
                  AND deleted_at IS NULL
                """,
                (ticket_id,),
            )
    @retry_transaction
    async def register_message(
        self,
        ticket_id: int,
        user_id: int,
        direction: str,
        content_type: str,
        text: str | None = None,
        message_type: str = "pcklub_bot",
        status: str = "pending",
        user_chat_msg_id: int | None = None,
        topic_msg_id: int | None = None,
        actor_tg_id: int | None = None,
    ) -> int:
        now = _utc_now()
        actor_type = "user" if direction == "to_support" else "support"
        effective_actor_id = actor_tg_id if actor_tg_id is not None else (user_id if actor_type == "user" else None)

        async with self.transaction() as cur:
            await cur.execute(
                """
                INSERT INTO messages (
                    ticket_id, user_id, direction, message_type, content_type,
                    text, status, user_chat_msg_id, topic_msg_id, created_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    ticket_id,
                    user_id,
                    direction,
                    message_type,
                    content_type,
                    text,
                    status,
                    user_chat_msg_id,
                    topic_msg_id,
                    now,
                ),
            )
            message_id = cur.lastrowid

            await cur.execute(
                "UPDATE tickets SET last_state_modification = %s WHERE ticket_id = %s",
                (now, ticket_id),
            )
            await self._insert_log(
                cur,
                actor_type=actor_type,
                actor_tg_id=effective_actor_id,
                action="message_registered",
                ticket_id=ticket_id,
                message_id=message_id,
                target_user_id=user_id,
                details={"direction": direction, "content_type": content_type},
            )
            return message_id

    async def get_message(self, message_id: int) -> dict[str, Any] | None:
        async with self.cursor() as cur:
            await cur.execute("SELECT * FROM messages WHERE message_id = %s", (message_id,))
            return await cur.fetchone()

    async def get_message_by_tg(self, chat_id: int, tg_msg_id: int) -> dict[str, Any] | None:
        async with self.cursor() as cur:
            if chat_id == SUPPORT_GROUP_ID:
                await cur.execute(
                    "SELECT * FROM messages WHERE topic_msg_id = %s LIMIT 1",
                    (tg_msg_id,),
                )
            else:
                await cur.execute(
                    """
                    SELECT * FROM messages
                    WHERE user_id = %s AND user_chat_msg_id = %s
                    LIMIT 1
                    """,
                    (chat_id, tg_msg_id),
                )
            return await cur.fetchone()

    @retry_transaction
    async def update_message(
        self,
        message_id: int,
        text: str | None = None,
        status: str | None = None,
        user_chat_msg_id: int | None = None,
        topic_msg_id: int | None = None,
        actor_type: str = "support",
        actor_tg_id: int | None = None,
    ) -> None:
        now = _utc_now()
        async with self.transaction() as cur:
            await cur.execute(
                "SELECT * FROM messages WHERE message_id = %s FOR UPDATE",
                (message_id,),
            )
            msg = await cur.fetchone()
            if not msg:
                return

            clauses: list[str] = []
            params: list[Any] = []

            if text is not None:
                clauses.extend(["text = %s", "edited_at = %s"])
                params.extend([text, now])
            if status is not None:
                clauses.append("status = %s")
                params.append(status)
            if user_chat_msg_id is not None:
                clauses.append("user_chat_msg_id = %s")
                params.append(user_chat_msg_id)
            if topic_msg_id is not None:
                clauses.append("topic_msg_id = %s")
                params.append(topic_msg_id)

            if not clauses:
                return

            params.append(message_id)
            await cur.execute(
                f"UPDATE messages SET {', '.join(clauses)} WHERE message_id = %s",
                params,
            )

            if text is not None:
                await self._insert_log(
                    cur,
                    actor_type=actor_type,
                    actor_tg_id=actor_tg_id,
                    action="message_edited",
                    ticket_id=msg["ticket_id"],
                    message_id=message_id,
                    target_user_id=msg["user_id"],
                    details={"old_text": msg["text"], "new_text": text},
                )

    @retry_transaction
    async def delete_message(
        self,
        message_id: int,
        actor_type: str = "support",
        actor_tg_id: int | None = None,
    ) -> None:
        now = _utc_now()
        async with self.transaction() as cur:
            await cur.execute(
                "SELECT ticket_id, user_id FROM messages WHERE message_id = %s FOR UPDATE",
                (message_id,),
            )
            msg = await cur.fetchone()
            if not msg:
                return

            await cur.execute(
                "UPDATE messages SET deleted_at = %s WHERE message_id = %s",
                (now, message_id),
            )
            await self._insert_log(
                cur,
                actor_type=actor_type,
                actor_tg_id=actor_tg_id,
                action="message_deleted",
                ticket_id=msg["ticket_id"],
                message_id=message_id,
                target_user_id=msg["user_id"],
            )

    async def list_ticket_messages(self, ticket_id: int) -> list[dict[str, Any]]:
        async with self.cursor() as cur:
            await cur.execute(
                """
                SELECT * FROM messages
                WHERE ticket_id = %s AND deleted_at IS NULL
                ORDER BY created_at ASC, message_id ASC
                """,
                (ticket_id,),
            )
            return await cur.fetchall()

    @retry_transaction
    async def add_attachment(
        self,
        message_id: int,
        file_id: str,
        file_unique_id: str,
        file_name: str | None = None,
        mime_type: str | None = None,
        file_size: int | None = None,
    ) -> int:
        async with self.transaction() as cur:
            await cur.execute(
                """
                INSERT INTO attachments (
                    message_id, file_id, file_unique_id, file_name, mime_type, file_size
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (message_id, file_id, file_unique_id, file_name, mime_type, file_size),
            )
            return cur.lastrowid

    # =====================================================================
    # LOGS (PUBLIC API)
    # =====================================================================
    @retry_transaction
    async def add_log(
        self,
        actor_type: str,
        action: str,
        actor_tg_id: int | None = None,
        ticket_id: int | None = None,
        message_id: int | None = None,
        target_user_id: int | None = None,
        details: dict[str, Any] | None = None,
        level: str = "info",
    ) -> int:
        async with self.transaction() as cur:
            return await self._insert_log(
                cur,
                actor_type=actor_type,
                action=action,
                actor_tg_id=actor_tg_id,
                ticket_id=ticket_id,
                message_id=message_id,
                target_user_id=target_user_id,
                details=details,
                level=level,
            )

    async def get_logs(
        self,
        ticket_id: int | None = None,
        user_id: int | None = None,
        action: str | None = None,
        since: datetime | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        conditions: list[str] = []
        params: list[Any] = []

        if ticket_id is not None:
            conditions.append("ticket_id = %s")
            params.append(ticket_id)
        if user_id is not None:
            conditions.append("(target_user_id = %s OR actor_tg_id = %s)")
            params.extend([user_id, user_id])
        if action is not None:
            conditions.append("action = %s")
            params.append(action)
        if since is not None:
            conditions.append("created_at >= %s")
            params.append(_to_naive_utc(since))

        where_sql = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        params.append(limit)

        async with self.cursor() as cur:
            await cur.execute(
                f"""
                SELECT * FROM logs
                {where_sql}
                ORDER BY created_at DESC, log_id DESC
                LIMIT %s
                """,
                params,
            )
            return await cur.fetchall()

    async def get_ticket_history(self, ticket_id: int) -> list[dict[str, Any]]:
        async with self.cursor() as cur:
            await cur.execute(
                """
                SELECT * FROM logs
                WHERE ticket_id = %s
                ORDER BY created_at ASC, log_id ASC
                """,
                (ticket_id,),
            )
            return await cur.fetchall()

    async def get_user_history(self, tg_id: int) -> list[dict[str, Any]]:
        async with self.cursor() as cur:
            await cur.execute(
                """
                SELECT * FROM logs
                WHERE target_user_id = %s OR actor_tg_id = %s
                ORDER BY created_at ASC, log_id ASC
                """,
                (tg_id, tg_id),
            )
            return await cur.fetchall()



    async def list_tickets_for_topic_cleanup(self, cutoff_utc: datetime) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            async with conn.cursor(aiomysql.DictCursor) as cur:
                await cur.execute(
                    """
                    SELECT t.*
                    FROM tickets t
                    WHERE t.state IN ('resolved', 'archived')
                      AND t.topic_id IS NOT NULL
                      AND t.created_at < %s
                      AND NOT EXISTS (
                          SELECT 1
                          FROM logs l
                          WHERE l.ticket_id = t.ticket_id
                            AND l.action = 'topic_deleted'
                      )
                    ORDER BY t.ticket_id ASC
                    """,
                    (cutoff_utc,),
                )
                return await cur.fetchall()



    async def get_message_by_topic_msg(self, topic_msg_id: int) -> dict | None:
        async with self.pool.acquire() as conn:
            async with conn.cursor(aiomysql.DictCursor) as cur:
                await cur.execute(
                    """
                    SELECT *
                    FROM messages
                    WHERE topic_msg_id = %s
                      AND deleted_at IS NULL
                    ORDER BY message_id DESC
                    LIMIT 1
                    """,
                    (topic_msg_id,),
                )
                return await cur.fetchone()


    async def get_agent_active_tickets(self, agent_tg_id: int) -> list[dict[str, Any]]:
        query = """
            SELECT * FROM tickets
            WHERE support_assignee_nickname = %s
              AND state IN ('new', 'open', 'waiting_for_user')
            ORDER BY last_state_modification DESC
        """
        async with self.pool.acquire() as conn:
            async with conn.cursor(aiomysql.DictCursor) as cur:
                await cur.execute(query, (agent_tg_id,))
                return await cur.fetchall()

    @retry_transaction
    async def clear_ticket_topic(
        self, ticket_id: int, topic_id: int, user_id: int, reason: str,
    ) -> None:
        async with self.transaction() as cur:
            await cur.execute(
                """
                UPDATE tickets
                SET topic_id = NULL, card_message_id = NULL
                WHERE ticket_id = %s AND topic_id = %s AND state = 'archived'
                """,
                (ticket_id, topic_id),
            )
            if cur.rowcount:
                await self._insert_log(
                    cur, actor_type="system", action="topic_deleted",
                    ticket_id=ticket_id, target_user_id=user_id,
                    details={"topic_id": topic_id, "reason": reason},
                )

    async def get_user_tickets_page(
        self,
        user_id: int,
        limit: int = 4,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        async with self.cursor() as cur:
            await cur.execute(
                "SELECT COUNT(*) AS cnt FROM tickets WHERE user_id = %s",
                (user_id,),
            )
            count_row = await cur.fetchone()
            total = int(count_row["cnt"]) if count_row else 0

            await cur.execute(
                """
                SELECT
                    t.*,
                    (
                        SELECT m.text
                        FROM messages m
                        WHERE m.ticket_id = t.ticket_id
                          AND m.direction = 'to_support'
                          AND m.deleted_at IS NULL
                        ORDER BY m.message_id ASC
                        LIMIT 1
                    ) AS first_msg_text,
                    (
                        SELECT m.content_type
                        FROM messages m
                        WHERE m.ticket_id = t.ticket_id
                          AND m.direction = 'to_support'
                          AND m.deleted_at IS NULL
                        ORDER BY m.message_id ASC
                        LIMIT 1
                    ) AS first_msg_type
                FROM tickets t
                WHERE t.user_id = %s
                ORDER BY t.ticket_id DESC
                LIMIT %s OFFSET %s
                """,
                (user_id, limit, offset),
            )
            rows = await cur.fetchall()
            return rows, total

    async def list_ticket_messages_with_attachments(
        self,
        ticket_id: int,
    ) -> list[dict[str, Any]]:
        messages = await self.list_ticket_messages(ticket_id)
        if not messages:
            return []

        msg_ids = [m["message_id"] for m in messages]
        placeholders = ", ".join(["%s"] * len(msg_ids))
        async with self.cursor() as cur:
            await cur.execute(
                f"""
                SELECT * FROM attachments
                WHERE message_id IN ({placeholders})
                ORDER BY attachment_id ASC
                """,
                msg_ids,
            )
            att_rows = await cur.fetchall()

        by_msg: dict[int, list[dict[str, Any]]] = {}
        for att in att_rows:
            by_msg.setdefault(att["message_id"], []).append(att)

        for m in messages:
            m["attachments"] = by_msg.get(m["message_id"], [])
        return messages

    async def get_active_history_preview(self, ticket_id: int) -> dict[str, Any] | None:
        now = _utc_now()
        async with self.cursor() as cur:
            await cur.execute(
                """
                SELECT * FROM ticket_history_previews
                WHERE ticket_id = %s AND expires_at > %s
                ORDER BY preview_id DESC
                LIMIT 1
                """,
                (ticket_id, now),
            )
            return await cur.fetchone()

    async def get_history_preview_by_topic(self, topic_id: int) -> dict[str, Any] | None:
        async with self.cursor() as cur:
            await cur.execute(
                """
                SELECT * FROM ticket_history_previews
                WHERE topic_id = %s
                ORDER BY preview_id DESC
                LIMIT 1
                """,
                (topic_id,),
            )
            return await cur.fetchone()

    @retry_transaction
    async def create_history_preview(
        self,
        ticket_id: int,
        topic_id: int,
        created_by: int | None,
        ttl_minutes: int = 30,
    ) -> int:
        async with self.transaction() as cur:
            await cur.execute(
                """
                INSERT INTO ticket_history_previews (
                    ticket_id, topic_id, created_by, created_at, expires_at
                )
                VALUES (%s, %s, %s, UTC_TIMESTAMP(), DATE_ADD(UTC_TIMESTAMP(), INTERVAL %s MINUTE))
                """,
                (ticket_id, topic_id, created_by, ttl_minutes),
            )
            return cur.lastrowid

    @retry_transaction
    async def extend_history_preview(self, preview_id: int, ttl_minutes: int = 30) -> None:
        async with self.transaction() as cur:
            await cur.execute(
                """
                UPDATE ticket_history_previews
                SET expires_at = DATE_ADD(UTC_TIMESTAMP(), INTERVAL %s MINUTE)
                WHERE preview_id = %s
                """,
                (ttl_minutes, preview_id),
            )

    async def list_expired_history_previews(self) -> list[dict[str, Any]]:
        now = _utc_now()
        async with self.cursor() as cur:
            await cur.execute(
                """
                SELECT * FROM ticket_history_previews
                WHERE expires_at <= %s
                ORDER BY preview_id ASC
                """,
                (now,),
            )
            return await cur.fetchall()

    @retry_transaction
    async def delete_history_preview_record(self, preview_id: int) -> None:
        async with self.transaction() as cur:
            await cur.execute(
                "DELETE FROM ticket_history_previews WHERE preview_id = %s",
                (preview_id,),
            )

    async def list_archived_tickets_with_topics(self) -> list[dict[str, Any]]:
        async with self.cursor() as cur:
            await cur.execute(
                """
                SELECT * FROM tickets
                WHERE state = 'archived' AND topic_id IS NOT NULL
                ORDER BY ticket_id ASC
                """
            )
            return await cur.fetchall()



    async def get_ticket_by_alert_msg(self, alert_message_id: int) -> dict[str, Any] | None:
        async with self.cursor() as cur:
            await cur.execute(
                "SELECT * FROM tickets WHERE alert_message_id = %s LIMIT 1",
                (alert_message_id,),
            )
            return await cur.fetchone()
