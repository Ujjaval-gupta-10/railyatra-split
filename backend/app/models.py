"""ORM models for Indian Railways stations, trains, and normalized timetable stops."""

from __future__ import annotations

from sqlalchemy import Float, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class Station(Base):
    """Railway station with geospatial coordinates and junction degree."""

    __tablename__ = "stations"

    code: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(150), nullable=False, index=True)
    state: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    zone: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    lng: Mapped[float | None] = mapped_column(Float, nullable=True)
    train_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, index=True)


class Train(Base):
    """Indian Railways train metadata."""

    __tablename__ = "trains"

    number: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(150), nullable=False, index=True)
    train_type: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    from_code: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    to_code: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    distance_km: Mapped[float | None] = mapped_column(Float, nullable=True)
    duration_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    classes: Mapped[str] = mapped_column(String(64), nullable=False, default="")


class Stop(Base):
    """Normalized timetable stop with integer minutes from Day 1 00:00."""

    __tablename__ = "stops"
    __table_args__ = (
        Index("ix_stops_station_train", "station_code", "train_number"),
        Index("ix_stops_train_seq", "train_number", "seq"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    train_number: Mapped[str] = mapped_column(
        String(16), ForeignKey("trains.number", ondelete="CASCADE"), nullable=False
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    station_code: Mapped[str] = mapped_column(
        String(16), ForeignKey("stations.code", ondelete="CASCADE"), nullable=False
    )
    arr_tod: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 0..1439 min of day
    dep_tod: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 0..1439 min of day
    arr_min: Mapped[int | None] = mapped_column(Integer, nullable=True)  # cumulative min
    dep_min: Mapped[int | None] = mapped_column(Integer, nullable=True)  # cumulative min
    day: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
