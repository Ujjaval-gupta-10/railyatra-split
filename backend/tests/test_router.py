"""Unit and API tests for RailYatra Split routing engine, overnight wrap, and endpoints."""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.main import app
from app.models import Station, Stop, Train
from app.services.router import (
    compute_booking_dates,
    compute_transfer_wait,
    estimate_approx_fares,
    find_routes,
    format_tod,
    has_travel_class,
    haversine_km,
    is_passenger_train,
    score_break_journey,
)
from scripts.ingest import build_classes_str, parse_time_tod


def _make_seeded_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    with SessionLocal() as db:
        db.add_all(
            [
                Station(code="NDLS", name="New Delhi", state="Delhi", lat=28.64, lng=77.22, train_count=100),
                Station(code="CNB", name="Kanpur Central", state="UP", lat=26.45, lng=80.35, train_count=90),
                Station(code="PNBE", name="Patna Jn", state="Bihar", lat=25.60, lng=85.14, train_count=80),
                Station(code="BAD", name="Tight Hub", state="UP", lat=26.0, lng=81.0, train_count=50),
            ]
        )
        db.add_all(
            [
                Train(number="10001", name="Direct Exp", from_code="NDLS", to_code="PNBE", classes="2A/3A/SL"),
                Train(number="10002", name="Leg1 Safe", from_code="NDLS", to_code="CNB", classes="3A/SL"),
                Train(number="10003", name="Leg2 Safe", from_code="CNB", to_code="PNBE", classes="3A/SL"),
                Train(number="10004", name="Leg1 Night", from_code="NDLS", to_code="BAD", classes="SL"),
                Train(number="10005", name="Leg2 Night", from_code="BAD", to_code="PNBE", classes="SL"),
            ]
        )
        db.add_all(
            [
                # Direct: 18:00 -> 08:00 (+1 day)
                Stop(train_number="10001", seq=1, station_code="NDLS", dep_tod=1080, dep_min=1080, day=1),
                Stop(train_number="10001", seq=2, station_code="PNBE", arr_tod=480, arr_min=1920, day=2),
                # Safe split via CNB: arrive 22:00, depart 23:30 (90 min wait)
                Stop(train_number="10002", seq=1, station_code="NDLS", dep_tod=960, dep_min=960, day=1),
                Stop(train_number="10002", seq=2, station_code="CNB", arr_tod=1320, arr_min=1320, day=1),
                Stop(train_number="10003", seq=1, station_code="CNB", dep_tod=1410, dep_min=1410, day=1),
                Stop(train_number="10003", seq=2, station_code="PNBE", arr_tod=360, arr_min=1800, day=2),
                # Overnight tight split via BAD: arrive 02:00, depart 02:50 (50 min wait)
                Stop(train_number="10004", seq=1, station_code="NDLS", dep_tod=1100, dep_min=1100, day=1),
                Stop(train_number="10004", seq=2, station_code="BAD", arr_tod=120, arr_min=1560, day=2),
                Stop(train_number="10005", seq=1, station_code="BAD", dep_tod=170, arr_min=1610, dep_min=1610, day=2),
                Stop(train_number="10005", seq=2, station_code="PNBE", arr_tod=500, arr_min=1940, day=2),
            ]
        )
        db.commit()
    return SessionLocal


def test_time_parsing_and_overnight_wrap() -> None:
    assert parse_time_tod("23:45:00") == 1425
    assert parse_time_tod("Source") is None
    assert format_tod(65) == "01:05"
    assert compute_transfer_wait(1410, 30) == 60  # 23:30 -> 00:30 = 60 min
    assert build_classes_str({"third_ac": 1, "sleeper": 1}) == "3A/SL"


def test_score_penalizes_tight_and_late_night() -> None:
    s_safe, lbl_safe, ov_safe = score_break_journey(300, 300, 100, 1200)
    s_risky, lbl_risky, ov_risky = score_break_journey(300, 300, 50, 120)
    assert lbl_safe == "Safe Buffer"
    assert ov_safe is False
    assert lbl_risky == "Tight Buffer"
    assert ov_risky is True
    assert s_safe < s_risky


def test_find_routes_direct_and_ranked_splits() -> None:
    SessionLocal = _make_seeded_session()
    with SessionLocal() as db:
        res = find_routes(db, "NDLS", "PNBE", min_buffer=45, max_buffer=240)
        assert len(res.direct) == 1
        assert res.direct[0].train_number == "10001"
        assert len(res.splits) == 2
        # Safe CNB split should outrank late-night tight BAD split
        assert res.splits[0].hub.code == "CNB"
        assert res.splits[0].buffer_label == "Safe Buffer"
        assert res.splits[0].wait_min == 90
        assert res.splits[1].overnight_warning is True


def test_api_endpoints() -> None:
    SessionLocal = _make_seeded_session()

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


def test_leg_path_and_exclude_passenger() -> None:
    assert is_passenger_train(Train(number="50001", name="Delhi Passenger", train_type="Pass")) is True
    assert is_passenger_train(Train(number="12306", name="Rajdhani Exp", train_type="Raj")) is False

    SessionLocal = _make_seeded_session()
    with SessionLocal() as db:
        db.add(Station(code="MID", name="Mid Stop", state="UP", lat=27.5, lng=78.8, train_count=10))
        db.add(Train(number="54001", name="Slow Passenger", train_type="Pass", from_code="NDLS", to_code="CNB"))
        db.add_all(
            [
                Stop(train_number="54001", seq=1, station_code="NDLS", dep_tod=950, dep_min=950, day=1),
                Stop(train_number="54001", seq=2, station_code="MID", arr_tod=1100, dep_tod=1105, arr_min=1100, dep_min=1105, day=1),
                Stop(train_number="54001", seq=3, station_code="CNB", arr_tod=1320, arr_min=1320, day=1),
            ]
        )
        db.commit()

        res_all = find_routes(db, "NDLS", "PNBE", min_buffer=45, max_buffer=240, exclude_passenger=False)
        assert len(res_all.splits) >= 1
        assert len(res_all.splits[0].leg1.path) >= 2

        res_fast = find_routes(db, "NDLS", "PNBE", min_buffer=45, max_buffer=240, exclude_passenger=True)
        for sp in res_fast.splits:
            assert sp.leg1.is_passenger is False
            assert sp.leg2.is_passenger is False


def test_train_suggest_and_halt_distance_calc() -> None:
    SessionLocal = _make_seeded_session()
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

    SessionLocal = _make_seeded_session()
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


def test_corridor_ellipse_excludes_absurd_detour_hubs() -> None:
    """Regional route DBG->RXL must pick nearby MFP over distant mega-hub BSL."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    with SessionLocal() as db:
        db.add_all(
            [
                Station(code="DBG", name="Darbhanga", state="Bihar", lat=26.157, lng=85.908, train_count=40),
                Station(code="RXL", name="Raxaul", state="Bihar", lat=26.987, lng=84.845, train_count=20),
                Station(code="MFP", name="Muzaffarpur", state="Bihar", lat=26.122, lng=85.390, train_count=25),
                Station(code="BSL", name="Bhusaval", state="MH", lat=21.045, lng=75.786, train_count=999),
            ]
        )
        db.add_all(
            [
                Train(number="111", name="DBG-MFP Exp", from_code="DBG", to_code="MFP", classes="SL"),
                Train(number="222", name="MFP-RXL Exp", from_code="MFP", to_code="RXL", classes="SL"),
                Train(number="333", name="DBG-BSL Exp", from_code="DBG", to_code="BSL", classes="SL"),
                Train(number="444", name="BSL-RXL Exp", from_code="BSL", to_code="RXL", classes="SL"),
            ]
        )
        db.add_all(
            [
                Stop(train_number="111", seq=1, station_code="DBG", dep_tod=600, dep_min=600, day=1),
                Stop(train_number="111", seq=2, station_code="MFP", arr_tod=720, arr_min=720, day=1),
                Stop(train_number="222", seq=1, station_code="MFP", dep_tod=790, dep_min=790, day=1),
                Stop(train_number="222", seq=2, station_code="RXL", arr_tod=950, arr_min=950, day=1),
                Stop(train_number="333", seq=1, station_code="DBG", dep_tod=600, dep_min=600, day=1),
                Stop(train_number="333", seq=2, station_code="BSL", arr_tod=2100, arr_min=2100, day=2),
                Stop(train_number="444", seq=1, station_code="BSL", dep_tod=2200, dep_min=2200, day=2),
                Stop(train_number="444", seq=2, station_code="RXL", arr_tod=4000, arr_min=4000, day=3),
            ]
        )
        db.commit()
        res = find_routes(db, "DBG", "RXL", min_buffer=45, max_buffer=240)
        assert [s.hub.code for s in res.splits] == ["MFP"]
        assert res.splits[0].total_min < 400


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

    SessionLocal = _make_seeded_session()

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
    SessionLocal = _make_seeded_session()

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
