from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from whale_market.commands import Command, DeliveryInput
from whale_market.domain import DeliveryTerms, Problem

NOW = datetime(2026, 12, 1, 8, tzinfo=UTC)
TICK = timedelta(microseconds=1)
LIMIT = timedelta(days=30)


@pytest.mark.parametrize(
    "size,valid",
    [(0, False), (1, False), (2, True), (99, True), (100, True), (101, False)],
)
def test_location_length(size, valid):
    terms = DeliveryTerms("校" * size, NOW + TICK)
    if valid:
        assert terms.validate(NOW) is None
    else:
        with pytest.raises(Problem) as exc:
            terms.validate(NOW)
        assert (exc.value.status, exc.value.code) == (422, "invalid_delivery")


@pytest.mark.parametrize(
    "delta,valid",
    [
        (-TICK, False),
        (timedelta(), False),
        (TICK, True),
        (LIMIT - TICK, True),
        (LIMIT, True),
        (LIMIT + TICK, False),
    ],
)
def test_meeting_window(delta, valid):
    terms = DeliveryTerms("南门", NOW + delta)
    if valid:
        assert terms.validate(NOW) is None
    else:
        with pytest.raises(Problem) as exc:
            terms.validate(NOW)
        assert (exc.value.status, exc.value.code) == (422, "invalid_delivery")


def reserve(when):
    return Command(
        action="reserve",
        submission_key=UUID(int=1),
        product_id=1,
        version=1,
        delivery=DeliveryInput(location=" 南门 ", meeting_at=when),
    )


@pytest.mark.parametrize(
    "when", ["0001-01-01T00:00:00+01:00", "9999-12-31T23:59:59-01:00"]
)
@pytest.mark.parametrize("path", ["domain", "digest"])
def test_unrepresentable_utc(when, path):
    command = reserve(when)
    with pytest.raises(Problem) as exc:
        if path == "domain":
            command.delivery.to_domain()
        else:
            _ = command.digest
    assert (exc.value.status, exc.value.code) == (422, "invalid_delivery")


def test_same_instant_same_digest():
    local = reserve("2026-12-01T16:00:00+08:00")
    assert local.digest == reserve("2026-12-01T08:00:00Z").digest
    assert local.delivery.to_domain() == DeliveryTerms("南门", NOW)


def test_naive_time():
    with pytest.raises(Problem) as exc:
        reserve("2026-12-01T16:00:00").delivery.to_domain()
    assert exc.value.code == "invalid_delivery"
