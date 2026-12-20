"""Shared in-memory SQLite fixtures for RailYatra Split tests."""

from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import Station, Stop, Train


def make_seeded_session():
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
