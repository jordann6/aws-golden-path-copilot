from datetime import date

import pytest

from copilot.idp.pricing import estimate, table

CASES = [(c, w, s) for c in ("aws", "azure", "gcp") for w in ("database", "webservice")
         for s in ("small", "medium", "large")]


@pytest.mark.parametrize("cloud, workload, size", CASES)
def test_every_offer_has_an_estimate(cloud, workload, size):
    e = estimate(cloud, workload, size, date(2026, 12, 24))
    assert 0 <= e.low_usd <= e.high_usd and e.high_usd > 0
    assert e.unpriced and len(e.notes) == 1
    for line in e.lines:
        read = "2026-12-26" if "https://cloud.google.com/sql/" in line else "2026-12-24"
        assert "https://" in line and f"read {read}" in line


def test_every_price_has_a_source_a_date_and_a_confidence():
    for price in table()["prices"].values():
        assert price["source"].startswith("https://") and isinstance(price["read"], date)
        assert price["confidence"] in ("confirmed", "estimate") and price["usd"] > 0


def test_known_totals():
    # 730 x 0.016 + 20 x 0.115 + 0.40
    assert estimate("aws", "database", "small").high_usd == 14.38
    # 730 x (0.25 x 0.03238 + 0.5 x 0.00356)
    assert estimate("aws", "webservice", "small").high_usd == 7.21
    busy = estimate("azure", "webservice", "small")
    assert (busy.low_usd, busy.high_usd) == (0, 19.71)


def test_cloud_sql_prices_are_confirmed():
    for size in ("small", "medium", "large"):
        assert "unconfirmed" not in estimate("gcp", "database", size).text()


def test_unconfirmed_and_old_prices_say_so(monkeypatch):
    # No price in the table is unconfirmed, so one is made so for this test.
    monkeypatch.setitem(table()["prices"]["gcp-db-f1-micro"], "confidence", "estimate")
    text = estimate("gcp", "database", "small", date(2027, 6, 1)).text()
    assert "It includes unconfirmed prices." in text.splitlines()[0]
    assert "unconfirmed" not in estimate("aws", "database", "small").text()
    assert "unconfirmed estimate" in text and "need to be read again" in text
