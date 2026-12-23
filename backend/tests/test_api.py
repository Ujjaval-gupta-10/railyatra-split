"""API endpoint tests for search, train schedules, fares, dates, and status."""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.db import get_db
from app.main import app
from app.models import Station, Stop, Train
from app.services.router import (
    compute_booking_dates,
    estimate_approx_fares,
    find_routes,
    has_travel_class,
    haversine_km,
)
from tests.conftest import make_seeded_session


def test_api_endpoints() -> None:
    SessionLocal = make_seeded_session()

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)

    assert client.get("/health").json()["stations"] == 4
    assert client.get("/stations/suggest?q=nd").json()["suggestions"][0]["code"] == "NDLS"
    assert client.get("/routes/search?from=NDLS&to=PNBE").status_code == 200
    assert client.get("/trains/10001").json()["name"] == "Direct Exp"
    assert "RailYatra Split" in client.get("/").text


def test_train_suggest_and_halt_distance_calc() -> None:
    SessionLocal = make_seeded_session()
    with SessionLocal() as db:
        db.add(Station(code="MID", name="Mid Junction", state="UP", lat=27.5, lng=78.8, train_count=15))
        db.add(Station(code="PAS", name="Pass Station", state="UP", lat=26.9, lng=79.5, train_count=5))
        db.add(Train(number="12629", name="Sampark Kranti", from_code="NDLS", to_code="CNB", distance_km=440.0, classes="2A/3A/SL"))
        db.add_all(
            [
                Stop(train_number="12629", seq=1, station_code="NDLS", dep_tod=900, dep_min=900, day=1),
                Stop(train_number="12629", seq=2, station_code="MID", arr_tod=1020, dep_tod=1025, arr_min=1020, dep_min=1025, day=1),
                Stop(train_number="12629", seq=3, station_code="PAS", arr_tod=1100, dep_tod=1100, arr_min=1100, dep_min=1100, day=1),
                Stop(train_number="12629", seq=4, station_code="CNB", arr_tod=1200, arr_min=1200, day=1),
            ]
        )
        db.commit()

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)

    sugg = client.get("/trains/suggest?q=1262").json()["suggestions"]
    assert len(sugg) == 1
    assert sugg[0]["number"] == "12629"

    detail = client.get("/trains/12629").json()
    stops = detail["stops"]
    assert stops[0]["distance_km"] == 0
    assert stops[-1]["distance_km"] == 440
    assert stops[1]["is_halt"] is True
    assert stops[1]["halt_min"] == 5
    assert stops[2]["is_halt"] is False
    assert stops[2]["halt_min"] is None


def test_class_filter_fares_and_edge_cases() -> None:
    assert has_travel_class("1A/2A/3A/SL", "sl") is True
    assert has_travel_class("CC/EC", "SL") is False
    assert has_travel_class("CC", None) is True
    assert has_travel_class("", "3A") is False

    fares = estimate_approx_fares(500, "SL/3A")
    assert set(fares.keys()) == {"SL", "3A"}
    assert fares["3A"] > fares["SL"]
    assert fares["SL"] % 5 == 0
    assert estimate_approx_fares(None, "SL") == {}

    dist = haversine_km(28.64, 77.22, 25.60, 85.14)
    assert dist is not None and 800 < dist < 900

    SessionLocal = make_seeded_session()
    with SessionLocal() as db:
        db.add(Train(number="12004", name="CC Only Shatabdi", train_type="Shtb", from_code="NDLS", to_code="CNB", classes="CC"))
        db.add_all(
            [
                Stop(train_number="12004", seq=1, station_code="NDLS", dep_tod=955, dep_min=955, day=1),
                Stop(train_number="12004", seq=2, station_code="CNB", arr_tod=1315, arr_min=1315, day=1),
            ]
        )
        db.commit()

        # SL filter must exclude CC-only Shatabdi and keep SL trains
        sl_res = find_routes(db, "NDLS", "PNBE", travel_class="SL")
        assert len(sl_res.splits) >= 1
        for sp in sl_res.splits:
            assert sp.leg1.train_number != "12004"
            assert "SL" in sp.approx_fares

        # CC filter must return zero splits (no CC leg2 in fixture)
        cc_res = find_routes(db, "NDLS", "PNBE", travel_class="CC")
        assert cc_res.splits == []

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)

    assert client.get("/routes/search?from=NDLS&to=NDLS").status_code == 400
    assert client.get("/routes/search?from=NDLS&to=PNBE&min_buffer=200&max_buffer=60").status_code == 400
    assert client.get("/trains/99999").status_code == 404
    assert client.get("/routes/search?from=NDLS&to=PNBE&class=SL").status_code == 200


def test_booking_dates_and_date_query_param() -> None:
    today = date(2026, 12, 20)
    j, tk, adv, st = compute_booking_dates("2026-12-21", today_ist=today)
    assert (j, tk, adv) == ("2026-12-21", "2026-12-20", "2026-10-22")
    assert "Tatkal window today" in st

    _, _, _, st_past = compute_booking_dates("2026-12-19", today_ist=today)
    assert st_past == "Past date selected"

    _, _, _, st_far = compute_booking_dates("2027-04-01", today_ist=today)
    assert "General opens" in st_far

    with pytest.raises(ValueError):
        compute_booking_dates("not-a-date", today_ist=today)

    SessionLocal = make_seeded_session()

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    res = client.get("/routes/search?from=NDLS&to=PNBE&date=2026-12-25")
    assert res.status_code == 200
    body = res.json()
    assert body["journey_date"] == "2026-12-25"
    assert body["tatkal_open_date"] == "2026-12-24"
    assert client.get("/routes/search?from=NDLS&to=PNBE&date=bad").status_code == 400


def test_train_status_endpoint_and_interpolation() -> None:
    SessionLocal = make_seeded_session()

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)

    # Origin (at_min=0) for seeded train 10001 (NDLS 18:00 -> PNBE 08:00+1, span 840m)
    r0 = client.get("/trains/10001/status?at_min=0")
    assert r0.status_code == 200
    d0 = r0.json()
    assert d0["is_live"] is False
    assert d0["source"] == "scheduled_estimate"
    assert d0["total_span_min"] == 840
    assert d0["stops"][0]["status"] == "at_station"
    assert d0["stops"][0]["lat"] == pytest.approx(28.64)
    assert d0["position"]["at_station"] is True

    # Exact midpoint interpolation (420m / 840m = 0.5)
    rm = client.get("/trains/10001/status?at_min=420")
    assert rm.status_code == 200
    dm = rm.json()
    assert dm["elapsed_min"] == 420
    assert dm["position"]["at_station"] is False
    assert dm["position"]["segment_progress"] == pytest.approx(0.5)
    assert dm["position"]["lat"] == pytest.approx((28.64 + 25.60) / 2, abs=0.01)
    assert dm["stops"][0]["status"] == "passed"
    assert dm["stops"][1]["status"] == "upcoming"

    # Destination (at_min=840)
    rdst = client.get("/trains/10001/status?at_min=840")
    assert rdst.status_code == 200
    assert rdst.json()["stops"][-1]["status"] == "at_station"

    # Unknown train returns 404
    assert client.get("/trains/99999/status").status_code == 404

    # Train detail also includes coordinates for GPS snapping
    rd = client.get("/trains/10001")
    assert rd.status_code == 200
    assert rd.json()["stops"][0]["lat"] == pytest.approx(28.64)


def test_seo_and_llms_endpoints() -> None:
    import json
    import re

    client = TestClient(app)

    llms = client.get("/llms.txt")
    assert llms.status_code == 200
    assert llms.text.startswith("# RailYatra Split")
    assert "\n> " in llms.text
    assert re.search(r"\[[^\]]+\]\(https://[^)]+\)", llms.text)
    assert "does not automate booking" in llms.text

    robots = client.get("/robots.txt")
    assert robots.status_code == 200
    assert "OAI-SearchBot" in robots.text
    assert "PerplexityBot" in robots.text
    assert "ClaudeBot" in robots.text
    assert "Sitemap: https://railyatra-split.onrender.com/sitemap.xml" in robots.text

    sm = client.get("/sitemap.xml")
    assert sm.status_code == 200
    assert "https://railyatra-split.onrender.com/" in sm.text

    home = client.get("/")
    assert home.status_code == 200
    assert 'rel="canonical" href="https://railyatra-split.onrender.com/"' in home.text
    assert "DDlnCLak748c8Iijm5vif_HafMm_zml80Qh5I7H4Imo" in home.text
    assert "3F8878A1F9A829E452F38D4C632B3C05" in home.text
    m = re.search(r'<script type="application/ld\+json">(.*?)</script>', home.text, re.S)
    assert m is not None
    ld = json.loads(m.group(1))
    types = {item["@type"] for item in ld["@graph"]}
    assert types == {"WebApplication", "FAQPage"}

    # Uptime monitors (e.g., UptimeRobot) and crawlers may send HEAD requests
    for path in ("/", "/robots.txt", "/sitemap.xml", "/llms.txt", "/BingSiteAuth.xml"):
        assert client.head(path).status_code == 200
    assert client.head("/health").status_code == 200
