"""Unit tests for break-journey routing, passenger filtering, and ellipse pruning."""

from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import Station, Stop, Train
from app.services.router import find_routes, is_passenger_train
from tests.conftest import make_seeded_session


def test_find_routes_direct_and_ranked_splits() -> None:
    SessionLocal = make_seeded_session()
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


def test_leg_path_and_exclude_passenger() -> None:
    assert is_passenger_train(Train(number="50001", name="Delhi Passenger", train_type="Pass")) is True
    assert is_passenger_train(Train(number="12306", name="Rajdhani Exp", train_type="Raj")) is False

    SessionLocal = make_seeded_session()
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
