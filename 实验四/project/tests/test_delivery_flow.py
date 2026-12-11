from datetime import UTC, datetime, timedelta

from whale_market.db import open_database
from whale_market.domain import Problem
from whale_market.workflow import ProductWorkflow


def test_invalid_then_valid_booking(market):
    product = market.publish()
    bad = market.command(
        market.buyer,
        "reserve",
        product,
        status=422,
        delivery={"location": "南门", "meeting_at": "0001-01-01T00:00:00+08:00"},
    )
    assert bad["detail"]["code"] == "invalid_delivery"
    with open_database(market.database_url) as conn:
        assert (
            conn.execute("SELECT count(*) AS n FROM reservation").fetchone()["n"] == 0
        )
    body = market.payload("reserve", product, delivery=market.delivery())
    first, replay = [
        market.request("POST", "/commands", market.buyer, json=body) for _ in range(2)
    ]
    assert first.status_code == replay.status_code == 201
    assert (
        replay.json()["replayed"]
        and replay.json()["operation"] == first.json()["operation"]
    )
    held = first.json()["operation"]
    assert held["product_status"] == "RESERVED"
    rid = held["reservation_id"]
    accepted = market.command(market.seller, "accept", held, reservation_id=rid)[
        "operation"
    ]
    assert accepted["reservation_status"] == "CONFIRMED"
    done = market.command(
        market.buyer, "complete", accepted, reservation_id=rid, received=True
    )["operation"]
    assert (done["product_status"], done["reservation_status"]) == ("SOLD", "COMPLETED")
    with open_database(market.database_url) as conn:
        assert conn.execute("SELECT status FROM reservation").fetchall() == [
            {"status": "COMPLETED"}
        ]
        assert conn.execute("SELECT status FROM product").fetchone()["status"] == "SOLD"


def test_expiry_batch_counts_only_commits(market, monkeypatch):
    market.reserve(market.publish())
    future = datetime.now(UTC) + timedelta(days=2)
    worker = ProductWorkflow(market.database_url, clock=lambda: future)

    def transient(*args):
        raise Problem(503, "retry_original", "暂时不可用")

    with monkeypatch.context() as m:
        m.setattr(worker, "expire_if_due", transient)
        assert worker.expire_batch(limit=1) == 0
        m.setattr(worker, "expire_if_due", lambda *args: False)
        assert worker.expire_batch(limit=1) == 0
    assert worker.expire_batch(limit=1) == 1
    assert worker.expire_batch(limit=1) == 0
