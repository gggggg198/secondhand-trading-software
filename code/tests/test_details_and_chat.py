from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from importlib.resources import files
from io import BytesIO
from threading import Barrier
from uuid import uuid4

import pytest
from conftest import DEFAULT_CONTENT
from PIL import Image
from psycopg.types.json import Jsonb

from whale_market.accounts import Account
from whale_market.commands import Command
from whale_market.db import apply_migrations, open_database
from whale_market.domain import canonical_digest
from whale_market.workflow import ProductWorkflow


def start(market, listed, buyer=None):
    response = market.request(
        "POST",
        "/conversations",
        buyer or market.buyer,
        json={"product_id": listed["product_id"]},
    )
    assert response.status_code == 200, response.text
    return response.json()["id"]


def upload(market, color, actor=None):
    image = BytesIO()
    Image.new("RGB", (8, 8), color).save(image, format="PNG")
    response = market.request(
        "POST",
        "/images",
        actor or market.seller,
        content=image.getvalue(),
        headers={"Content-Type": "image/png"},
    )
    assert response.status_code == 201
    return response.json()["id"]


def test_detail_photo_groups_publication_and_seller_page(market):
    covers = [upload(market, "navy"), upload(market, "green")]
    evidence = upload(market, "white")
    stranger = upload(market, "red", market.other)
    details = {
        **DEFAULT_CONTENT,
        "summary": "三模连接，原盒在",
        "image_ids": covers,
        "detail_image_ids": [evidence],
    }
    for invalid in (covers[:1], [stranger]):
        market.command(
            market.seller,
            "draft",
            content={**details, "detail_image_ids": invalid},
            status=422,
        )
    draft = market.command(market.seller, "draft", content=details)["operation"]
    review = market.command(market.seller, "submit", draft)["operation"]
    item_id = draft["product_id"]
    seller_id = market.seller.account.id
    assert market.request("GET", f"/sellers/{seller_id}").status_code == 404
    assert market.request("GET", f"/images/{evidence}").status_code == 404
    snapshot = market.product(item_id, market.admin)["review"]["content"]
    assert (
        snapshot["detail_image_ids"] == [evidence]
        and snapshot["summary"] == details["summary"]
    )
    market.command(market.admin, "approve", review, review_id=review["review_id"])

    listing = market.request("GET", "/products", params={"q": "原盒"}).json()["items"][
        0
    ]
    assert listing["image_ids"] == covers and "detail_image_ids" not in listing
    detail = market.product(item_id)
    assert (
        detail["detail_image_ids"] == [evidence]
        and detail["summary"] == details["summary"]
    )
    assert market.request("GET", f"/images/{evidence}").status_code == 200
    seller = market.request("GET", f"/sellers/{seller_id}").json()
    assert seller["username"] == market.seller.account.username
    assert seller["products"]["items"] == [listing]
    assert (
        seller["credit"]
        == detail["seller_credit"]
        == {
            "status": "unrated",
            "confidence_score": None,
            "completed_sales": 0,
            "completion_rate": None,
            "positive_feedback_rate": None,
        }
    )


def test_private_conversation_reused_and_messages_are_idempotent(market):
    listed = market.publish()
    conversation = start(market, listed)
    assert start(market, listed) == conversation
    assert start(market, listed, market.other) != conversation
    thread = f"/conversations/{conversation}"
    assert market.request("GET", thread).status_code == 401
    data = {"body": "请在图书馆面交 <原盒>", "submission_key": str(uuid4())}
    for outsider in (market.other, market.admin):
        assert market.request("GET", thread, outsider).status_code == 404
        assert (
            market.request(
                "POST", thread + "/messages", outsider, json=data
            ).status_code
            == 404
        )
    assert (
        market.request(
            "POST",
            "/conversations",
            market.seller,
            json={"product_id": listed["product_id"]},
        ).status_code
        == 403
    )
    first = market.request("POST", thread + "/messages", market.buyer, json=data)
    second = market.request("POST", thread + "/messages", market.buyer, json=data)
    assert (
        first.status_code == second.status_code == 201 and first.json() == second.json()
    )
    assert (
        market.request(
            "POST",
            thread + "/messages",
            market.buyer,
            json={**data, "body": "不同的消息"},
        ).status_code
        == 409
    )
    payload = market.request("GET", thread, market.seller).json()
    assert payload["history"]["total"] == 1
    assert payload["history"]["items"][0]["body"] == data["body"]
    inbox = market.request("GET", "/conversations", market.seller).json()
    assert inbox["total"] == 2 and inbox["items"][0]["last_message"] == data["body"]
    assert market.request("GET", "/conversations", market.admin).json()["total"] == 0


def test_conversation_deletion_is_private_idempotent_and_reopens_on_new_activity(
    market,
):
    listed = market.publish()
    conversation = start(market, listed)
    path = f"/conversations/{conversation}"
    seller_message = {"submission_key": str(uuid4()), "body": "支持在校内面交。"}
    posted = market.request(
        "POST", path + "/messages", market.seller, json=seller_message
    )
    assert posted.status_code == 201

    assert market.request("DELETE", path).status_code == 401
    for outsider in (market.other, market.admin):
        assert market.request("DELETE", path, outsider).status_code == 404
    for _ in range(2):
        deleted = market.request("DELETE", path, market.buyer)
        assert deleted.status_code == 204 and deleted.content == b""
    assert market.request("GET", "/conversations", market.buyer).json()["total"] == 0
    assert market.request("GET", path, market.buyer).status_code == 404
    assert market.request("GET", path, market.seller).json()["history"]["total"] == 1
    blocked = market.request(
        "POST", path + "/messages", market.buyer, json=seller_message
    )
    assert blocked.status_code == 404

    replay = market.request(
        "POST", path + "/messages", market.seller, json=seller_message
    )
    assert replay.status_code == 201 and replay.json() == posted.json()
    assert market.request("GET", "/conversations", market.buyer).json()["total"] == 0
    new_message = {"submission_key": str(uuid4()), "body": "周六上午方便吗？"}
    assert (
        market.request(
            "POST", path + "/messages", market.seller, json=new_message
        ).status_code
        == 201
    )
    assert market.request("GET", path, market.buyer).json()["history"]["total"] == 2

    assert market.request("DELETE", path, market.buyer).status_code == 204
    assert market.request("DELETE", path, market.seller).status_code == 204
    assert start(market, listed) == conversation
    assert market.request("GET", path, market.buyer).json()["history"]["total"] == 2
    assert market.request("GET", path, market.seller).status_code == 404


def test_conversation_deletion_preserves_reservation_and_new_offer_reopens_inbox(
    market,
):
    listed = market.publish()
    conversation = start(market, listed)
    terms = {"conversation_id": conversation, "delivery": market.delivery()}
    first = market.command(market.buyer, "offer", listed, offer_price="40", **terms)[
        "operation"
    ]
    chat = f"/conversations/{conversation}"
    booking = f"/reservations/{first['reservation_id']}"
    assert market.request("DELETE", chat, market.seller).status_code == 204
    seller_booking = market.request("GET", booking, market.seller).json()
    assert seller_booking["negotiated"] and seller_booking["status"] == "PENDING"
    assert "conversation_id" not in seller_booking
    assert (
        market.request("GET", booking, market.buyer).json()["conversation_id"]
        == conversation
    )
    assert market.request("GET", "/conversations", market.seller).json()["total"] == 0

    second = market.command(market.buyer, "offer", first, offer_price="45", **terms)[
        "operation"
    ]
    assert market.request("GET", "/conversations", market.seller).json()["total"] == 1
    assert (
        market.request("GET", chat, market.seller).json()["latest_offer"]["price"]
        == "45.00"
    )
    assert market.request("DELETE", chat, market.buyer).status_code == 204
    sold = market.command(
        market.seller, "accept_offer", second, reservation_id=second["reservation_id"]
    )["operation"]
    assert sold["product_status"] == "SOLD"
    buyer_booking = market.request(
        "GET", f"/reservations/{second['reservation_id']}", market.buyer
    ).json()
    assert buyer_booking["status"] == "COMPLETED" and buyer_booking["price"] == "45.00"
    assert market.request("GET", "/conversations", market.buyer).json()["total"] == 0


def test_revised_offer_replaces_pending_reservation_and_latest_can_close(market):
    listed = market.publish()
    conversation = start(market, listed)
    other_conversation = start(market, listed, market.other)
    inputs = {"conversation_id": conversation, "delivery": market.delivery()}
    pending = market.command(
        market.buyer, "offer", listed, offer_price="42.00", **inputs
    )["operation"]
    assert pending["product_status"] == "RESERVED"
    market.command(
        market.other, "reserve", pending, status=409, delivery=market.delivery()
    )
    market.command(
        market.buyer,
        "offer",
        pending,
        offer_price="40",
        status=404,
        **{**inputs, "conversation_id": other_conversation},
    )
    market.command(
        market.buyer, "offer", pending, offer_price="60", status=422, **inputs
    )
    thread = f"/conversations/{conversation}"
    assert (
        market.request("GET", thread, market.buyer).json()["latest_offer"]["status"]
        == "PENDING"
    )
    revised = market.command(
        market.buyer, "offer", pending, offer_price="45.80", **inputs
    )["operation"]
    market.command(
        market.seller,
        "accept_offer",
        revised,
        status=409,
        reservation_id=pending["reservation_id"],
    )
    market.command(
        market.seller,
        "accept",
        revised,
        status=409,
        reservation_id=revised["reservation_id"],
    )
    market.command(
        market.buyer,
        "accept_offer",
        revised,
        status=403,
        reservation_id=revised["reservation_id"],
    )
    payload = market.payload(
        "accept_offer", revised, reservation_id=revised["reservation_id"]
    )
    first = market.request("POST", "/commands", market.seller, json=payload).json()
    retry = market.request("POST", "/commands", market.seller, json=payload).json()
    assert retry["replayed"] and retry["operation"] == first["operation"]
    assert first["operation"]["reservation_status"] == "COMPLETED"
    assert first["operation"]["product_status"] == "SOLD"
    chat = market.request("GET", thread, market.seller).json()
    assert [(e["price"], e["status"]) for e in chat["history"]["items"]] == [
        ("45.80", "COMPLETED"),
        ("42.00", "CANCELLED"),
    ]
    booking = market.request(
        "GET", f"/reservations/{revised['reservation_id']}", market.buyer
    ).json()
    assert booking["price"] == "45.80" and booking["negotiated"]
    credit = market.request("GET", f"/sellers/{market.seller.account.id}").json()[
        "credit"
    ]
    assert credit["completed_sales"] == 1
    market.command(
        market.buyer,
        "offer",
        first["operation"],
        offer_price="41",
        status=409,
        **inputs,
    )


def test_rejected_and_expired_offers_release_product(market):
    listed = market.publish()
    conversation = start(market, listed)
    now = datetime.now(UTC)
    workflow = ProductWorkflow(market.database_url, clock=lambda: now)
    kwargs = {
        "conversation_id": conversation,
        "offer_price": "30",
        "delivery": market.delivery(now),
    }
    pending = market.command(market.buyer, "offer", listed, **kwargs)["operation"]
    rejected = market.command(
        market.seller,
        "reject_reservation",
        pending,
        reservation_id=pending["reservation_id"],
        reason="希望维持挂牌价",
    )["operation"]
    assert rejected["product_status"] == "PUBLISHED"
    second = market.command(market.buyer, "offer", rejected, **kwargs)["operation"]
    now += timedelta(hours=3)
    late = Command.model_validate(
        market.payload("accept_offer", second, reservation_id=second["reservation_id"])
    )
    assert (
        workflow.execute(late, market.seller.account).body["detail"]["code"]
        == "reservation_expired"
    )
    assert market.product(listed["product_id"])["status"] == "PUBLISHED"


def test_offer_and_regular_appointment_compete_for_one_slot(market):
    listed = market.publish()
    conversation = start(market, listed)
    client_commands = [
        (
            market.buyer,
            market.payload(
                "offer",
                listed,
                delivery=market.delivery(),
                conversation_id=conversation,
                offer_price="42",
            ),
        ),
        (market.other, market.payload("reserve", listed, delivery=market.delivery())),
    ]
    barrier = Barrier(2, timeout=10)
    workflow = ProductWorkflow(market.database_url)

    def run(item):
        actor, payload = item
        barrier.wait()
        return workflow.execute(Command.model_validate(payload), actor.account).status

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(run, client_commands)) == [201, 409]
    with open_database(market.database_url) as connection:
        assert (
            connection.execute("SELECT count(*) AS n FROM reservation").fetchone()["n"]
            == 1
        )


def test_offer_revision_failure_restores_original_pending_quote(market):
    listed = market.publish()
    conversation = start(market, listed)
    kwargs = {"conversation_id": conversation, "delivery": market.delivery()}
    first = market.command(market.buyer, "offer", listed, offer_price="41", **kwargs)[
        "operation"
    ]
    revision = Command.model_validate(
        market.payload("offer", first, offer_price="42", **kwargs)
    )

    def fail_before_commit(point):
        if point == "before_commit":
            raise RuntimeError("failed offer revision")

    with pytest.raises(RuntimeError, match="failed offer revision"):
        ProductWorkflow(market.database_url, checkpoint=fail_before_commit).execute(
            revision, market.buyer.account
        )
    chat = market.request("GET", f"/conversations/{conversation}", market.seller).json()
    assert chat["product_version"] == first["version"]
    assert (
        chat["latest_offer"]["price"] == "41.00"
        and chat["latest_offer"]["status"] == "PENDING"
    )
    assert chat["history"]["total"] == 1


def test_acceptance_and_quote_revision_cannot_both_succeed(market):
    listed = market.publish()
    conversation = start(market, listed)
    terms = {"conversation_id": conversation, "delivery": market.delivery()}
    first = market.command(market.buyer, "offer", listed, offer_price="40", **terms)[
        "operation"
    ]
    accept = market.payload(
        "accept_offer", first, reservation_id=first["reservation_id"]
    )
    revise = market.payload("offer", first, offer_price="45", **terms)
    barrier = Barrier(2, timeout=10)
    workflow = ProductWorkflow(market.database_url)

    def run(actor, payload):
        barrier.wait()
        return workflow.execute(Command.model_validate(payload), actor.account)

    with ThreadPoolExecutor(max_workers=2) as pool:
        acceptance = pool.submit(run, market.seller, accept)
        revision = pool.submit(run, market.buyer, revise)
        result = (acceptance.result().status, revision.result().status)

    chat = market.request("GET", f"/conversations/{conversation}", market.buyer).json()
    quote = chat["latest_offer"]
    if result == (200, 409):
        assert (chat["product_status"], quote["price"], quote["status"]) == (
            "SOLD",
            "40.00",
            "COMPLETED",
        )
    else:
        assert result == (409, 201)
        assert (chat["product_status"], quote["price"], quote["status"]) == (
            "RESERVED",
            "45.00",
            "PENDING",
        )


def test_upgrade_preserves_old_image_order_and_accepted_submission_key(
    empty_database_url,
):
    migrations = files("whale_market").joinpath("migrations")
    draft = Command(action="draft", submission_key=uuid4(), content=DEFAULT_CONTENT)
    old_body = draft.model_dump(
        mode="json", exclude={"submission_key", "conversation_id", "offer_price"}
    )
    for key in ("summary", "detail_image_ids"):
        del old_body["content"][key]
    old_digest = canonical_digest(old_body)
    previous = {
        "product_id": 1,
        "product_status": "DRAFT",
        "version": 1,
        "reservation_id": None,
        "reservation_status": None,
        "review_id": None,
        "review_status": None,
    }
    with open_database(empty_database_url) as connection:
        connection.execute("""
            CREATE TABLE schema_migration (
                name TEXT PRIMARY KEY, checksum TEXT NOT NULL,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        for name in ("001_accounts.sql", "002_marketplace.sql"):
            sql = migrations.joinpath(name).read_text(encoding="utf-8")
            connection.execute(sql, prepare=False)
            connection.execute(
                "INSERT INTO schema_migration (name, checksum) VALUES (%s, %s)",
                (name, sha256(sql.encode()).hexdigest()),
            )
        connection.execute(
            "INSERT INTO account (username, password_hash) VALUES ('LegacySeller', 'fixture')"
        )
        connection.execute(
            "INSERT INTO product (seller_id, status, created_at) VALUES (1, 'DRAFT', CURRENT_TIMESTAMP)"
        )
        legacy_image = uuid4()
        connection.execute(
            "INSERT INTO uploaded_image (id, owner_id, media_type, content) VALUES (%s, 1, 'image/png', %s)",
            (legacy_image, b"fixture"),
        )
        connection.execute(
            "INSERT INTO product_image VALUES (1, %s, 1)", (legacy_image,)
        )
        connection.execute(
            """
            INSERT INTO operation_result (actor_ref, action, submission_key, request_digest,
                product_id, http_status, body, recorded_at)
            VALUES ('1', 'draft', %s, %s, 1, 201, %s, CURRENT_TIMESTAMP)
            """,
            (
                draft.submission_key,
                old_digest,
                Jsonb(
                    {
                        "operation": {**previous, "changed": True},
                        "current": previous,
                        "replayed": False,
                    }
                ),
            ),
        )
    assert apply_migrations(empty_database_url) == [
        "003_product_details_and_chat.sql",
        "004_conversation_deletion.sql",
    ]
    assert draft.digest == old_digest
    replay = ProductWorkflow(empty_database_url).execute(
        draft, Account(1, "LegacySeller", False)
    )
    assert replay.status == 201 and replay.body["replayed"]
    assert replay.body["current"] == previous
    with open_database(empty_database_url) as connection:
        assert connection.execute(
            "SELECT kind, image_id, position FROM product_image"
        ).fetchone() == {
            "kind": "gallery",
            "image_id": legacy_image,
            "position": 1,
        }
