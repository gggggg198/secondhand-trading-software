from uuid import UUID

from .accounts import Account
from .db import open_database
from .domain import Problem, ProductStatus, forbidden, missing, text_value
from .queries import MarketQueries, money_strings, page_rows
from .store import restore_conversation

CONVERSATION_FROM = """
    conversation c JOIN product p ON p.id = c.product_id
    JOIN account b ON b.id = c.buyer_id JOIN account s ON s.id = p.seller_id
"""
CONVERSATION_FIELDS = """
    c.id, c.product_id, c.buyer_id, p.seller_id, b.username AS buyer_name,
    s.username AS seller_name, p.title AS product_title, p.price AS price,
    p.status AS product_status, p.version AS product_version
"""
PARTICIPANT = "(c.buyer_id = %s OR p.seller_id = %s)"
VISIBLE = "((c.buyer_id = %s AND NOT c.buyer_deleted) OR (p.seller_id = %s AND NOT c.seller_deleted))"
EVENTS = """
    (
        SELECT id, 'message' AS kind, sender_id, body, created_at,
            NULL::numeric AS price, NULL::text AS status
        FROM chat_message WHERE conversation_id = %s
        UNION ALL
        SELECT id, 'offer', buyer_id, reason, created_at, price, status
        FROM reservation WHERE conversation_id = %s
    ) AS event
"""


class Conversations:
    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self.queries = MarketQueries(database_url)

    def start(self, actor: Account, product_id: int) -> dict:
        with open_database(self.database_url) as connection:
            product = connection.execute(
                "SELECT seller_id, status FROM product WHERE id = %s FOR SHARE",
                (product_id,),
            ).fetchone()
            if product is None:
                raise missing("商品")
            if product["seller_id"] == actor.id:
                raise forbidden()
            existing = connection.execute(
                """
                UPDATE conversation SET buyer_deleted = FALSE
                WHERE product_id = %s AND buyer_id = %s RETURNING id
                """,
                (product_id, actor.id),
            ).fetchone()
            if existing:
                return existing
            if product["status"] != ProductStatus.PUBLISHED:
                raise missing("商品")
            return connection.execute(
                """
                INSERT INTO conversation (product_id, buyer_id) VALUES (%s, %s)
                ON CONFLICT (product_id, buyer_id) DO UPDATE SET buyer_deleted = FALSE
                RETURNING id
                """,
                (product_id, actor.id),
            ).fetchone()

    @staticmethod
    def _thread(
        connection, conversation_id: int, actor: Account, *, lock: bool = False
    ) -> dict:
        row_lock = " FOR UPDATE OF c" if lock else ""
        row = connection.execute(
            f"SELECT {CONVERSATION_FIELDS} FROM {CONVERSATION_FROM} WHERE c.id = %s AND {VISIBLE}{row_lock}",
            (conversation_id, actor.id, actor.id),
        ).fetchone()
        if row is None:
            raise missing("会话")
        return money_strings(row)

    def inbox(self, actor: Account, page: int) -> dict:
        with self.queries.read_connection() as connection:
            rows = page_rows(
                connection,
                """
                c.id, p.title AS product_title, p.id AS product_id,
                c.buyer_id, p.seller_id, b.username AS buyer_name, s.username AS seller_name,
                msg.body AS last_message, offer.status AS last_offer_status,
                GREATEST(c.created_at, msg.created_at, offer.updated_at) AS activity_at
                """,
                CONVERSATION_FROM
                + """
                LEFT JOIN LATERAL (
                    SELECT body, created_at FROM chat_message WHERE conversation_id = c.id
                    ORDER BY id DESC LIMIT 1
                ) msg ON TRUE
                LEFT JOIN LATERAL (
                    SELECT status, updated_at FROM reservation WHERE conversation_id = c.id
                    ORDER BY id DESC LIMIT 1
                ) offer ON TRUE
                """,
                [VISIBLE],
                [actor.id, actor.id],
                "activity_at DESC, c.id DESC",
                page,
            )
        return rows

    def delete(self, actor: Account, conversation_id: int) -> None:
        with open_database(self.database_url) as connection:
            result = connection.execute(
                f"""
                UPDATE conversation c SET
                    buyer_deleted = c.buyer_deleted OR c.buyer_id = %s,
                    seller_deleted = c.seller_deleted OR p.seller_id = %s
                FROM product p WHERE p.id = c.product_id AND c.id = %s AND {PARTICIPANT}
                """,
                (actor.id, actor.id, conversation_id, actor.id, actor.id),
            )
            if result.rowcount == 0:
                raise missing("会话")

    def thread(self, actor: Account, conversation_id: int, page: int) -> dict:
        with self.queries.read_connection() as connection:
            thread = self._thread(connection, conversation_id, actor)
            latest = connection.execute(
                """
                SELECT id, price, status, reason, location, meeting_at,
                    LEAST(created_at + INTERVAL '24 hours', meeting_at) AS deadline
                FROM reservation WHERE conversation_id = %s ORDER BY id DESC LIMIT 1
                """,
                (conversation_id,),
            ).fetchone()
            history = page_rows(
                connection,
                "event.*",
                EVENTS,
                [],
                [conversation_id, conversation_id],
                "created_at DESC, kind DESC, id DESC",
                page,
            )
        return {
            **thread,
            "latest_offer": money_strings(latest) if latest else None,
            "history": {
                **history,
                "items": [money_strings(row) for row in history["items"]],
            },
        }

    def send(
        self, actor: Account, conversation_id: int, key: UUID, message: str
    ) -> dict:
        body = text_value(message, 1000)
        if not body:
            raise Problem(422, "empty_message", "请输入要发送的消息。")
        with open_database(self.database_url) as connection:
            self._thread(connection, conversation_id, actor, lock=True)
            row = connection.execute(
                """
                INSERT INTO chat_message (conversation_id, sender_id, submission_key, body)
                VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING RETURNING id
                """,
                (conversation_id, actor.id, key, body),
            ).fetchone()
            if row:
                restore_conversation(connection, conversation_id)
                return row
            previous = connection.execute(
                """
                SELECT id, body FROM chat_message
                WHERE conversation_id = %s AND sender_id = %s AND submission_key = %s
                """,
                (conversation_id, actor.id, key),
            ).fetchone()
            if previous["body"] != body:
                raise Problem(
                    409, "submission_conflict", "此提交标记已经用于其他消息。"
                )
            return {"id": previous["id"]}
