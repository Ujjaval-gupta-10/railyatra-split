"""Ingest open-source DataMeet Indian Railways GeoJSON/JSON files into SQLite/PostgreSQL.

Handles:
- stations.json (GeoJSON FeatureCollection)
- trains.json (GeoJSON FeatureCollection)
- schedules.json (JSON array of timetable stops)
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.models import Station, Stop, Train  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)


def parse_time_tod(raw: str | None) -> int | None:
    """Parse 'HH:MM:SS' or 'HH:MM' into minutes since midnight (0..1439)."""
    if not raw:
        return None
    s = str(raw).strip()
    if not s or s.lower() in {"none", "null", "source", "destination", "na", "n/a"}:
        return None
    parts = s.split(":")
    if len(parts) < 2:
        return None
    try:
        hh = int(parts[0])
        mm = int(parts[1])
    except ValueError:
        return None
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        return None
    return hh * 60 + mm


def build_classes_str(props: dict[str, Any]) -> str:
    """Convert DataMeet boolean class flags into compact label like '1A/2A/3A/SL'."""
    mapping = [
        ("first_ac", "1A"),
        ("second_ac", "2A"),
        ("third_ac", "3A"),
        ("chair_car", "CC"),
        ("sleeper", "SL"),
        ("first_class", "FC"),
    ]
    out = [label for key, label in mapping if props.get(key)]
    return "/".join(out)


def ingest_data_dir(data_dir: Path) -> tuple[int, int, int]:
    """Load stations.json, trains.json, and schedules.json into the database."""
    stations_path = data_dir / "stations.json"
    trains_path = data_dir / "trains.json"
    schedules_path = data_dir / "schedules.json"

    for p in (stations_path, trains_path, schedules_path):
        if not p.exists():
            raise FileNotFoundError(f"Missing dataset file: {p}")

    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)

    with open(stations_path, "r", encoding="utf-8") as f:
        stations_geo = json.load(f)
    with open(trains_path, "r", encoding="utf-8") as f:
        trains_geo = json.load(f)
    with open(schedules_path, "r", encoding="utf-8") as f:
        schedules_raw = json.load(f)

    # 1. Stations
    station_rows: dict[str, dict[str, Any]] = {}
    for feat in stations_geo.get("features") or []:
        props = feat.get("properties") or {}
        code = str(props.get("code") or "").strip().upper()
        if not code:
            continue
        geom = feat.get("geometry") or {}
        coords = geom.get("coordinates") if isinstance(geom, dict) else None
        lng, lat = (None, None)
        if isinstance(coords, list) and len(coords) >= 2:
            try:
                lng = float(coords[0])
                lat = float(coords[1])
            except (TypeError, ValueError):
                lng, lat = None, None
        station_rows[code] = {
            "code": code,
            "name": str(props.get("name") or code).strip()[:150],
            "state": str(props.get("state") or "").strip()[:100],
            "zone": str(props.get("zone") or "").strip()[:32],
            "lat": lat,
            "lng": lng,
            "train_count": 0,
        }

    # 2. Trains
    train_rows: dict[str, dict[str, Any]] = {}
    for feat in trains_geo.get("features") or []:
        props = feat.get("properties") or {}
        num = str(props.get("number") or "").strip()
        if not num:
            continue
        dur_h = props.get("duration_h")
        dur_m = props.get("duration_m")
        duration_min = None
        if dur_h is not None or dur_m is not None:
            try:
                duration_min = int(dur_h or 0) * 60 + int(dur_m or 0)
            except (TypeError, ValueError):
                duration_min = None
        dist = None
        if props.get("distance") is not None:
            try:
                dist = float(props["distance"])
            except (TypeError, ValueError):
                dist = None
        train_rows[num] = {
            "number": num,
            "name": str(props.get("name") or num).strip()[:150],
            "train_type": str(props.get("type") or "").strip()[:32],
            "from_code": str(props.get("from_station_code") or "").strip().upper()[:16],
            "to_code": str(props.get("to_station_code") or "").strip().upper()[:16],
            "distance_km": dist,
            "duration_min": duration_min,
            "classes": build_classes_str(props),
        }

    # 3. Group stops by train_number preserving schedule sequence
    by_train: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in schedules_raw:
        tnum = str(row.get("train_number") or "").strip()
        scode = str(row.get("station_code") or "").strip().upper()
        if not tnum or not scode:
            continue
        if scode not in station_rows:
            station_rows[scode] = {
                "code": scode,
                "name": str(row.get("station_name") or scode).strip()[:150],
                "state": "",
                "zone": "",
                "lat": None,
                "lng": None,
                "train_count": 0,
            }
        if tnum not in train_rows:
            train_rows[tnum] = {
                "number": tnum,
                "name": str(row.get("train_name") or tnum).strip()[:150],
                "train_type": "",
                "from_code": "",
                "to_code": "",
                "distance_km": None,
                "duration_min": None,
                "classes": "",
            }
        by_train[tnum].append(row)

    stop_dicts: list[dict[str, Any]] = []
    station_trains: dict[str, set[str]] = defaultdict(set)

    for tnum, stops in by_train.items():
        # DataMeet schedules are ordered per train; sort by (day, id) safely
        stops.sort(key=lambda r: (int(r.get("day") or 1), int(r.get("id") or 0)))
        prev_cum = -1
        day_offset = 0
        for seq, r in enumerate(stops, start=1):
            scode = str(r.get("station_code") or "").strip().upper()
            arr_tod = parse_time_tod(r.get("arrival"))
            dep_tod = parse_time_tod(r.get("departure"))
            try:
                raw_day = int(r.get("day") or 1)
            except (TypeError, ValueError):
                raw_day = 1
            if raw_day < 1:
                raw_day = 1

            arr_min = ((raw_day - 1 + day_offset) * 1440 + arr_tod) if arr_tod is not None else None
            dep_min = ((raw_day - 1 + day_offset) * 1440 + dep_tod) if dep_tod is not None else None

            # Fix occasional day rollover glitches in historical snapshots
            ref = arr_min if arr_min is not None else dep_min
            if ref is not None and ref < prev_cum:
                if (prev_cum - ref) > 360:
                    day_offset += 1
                    if arr_min is not None:
                        arr_min += 1440
                    if dep_min is not None:
                        dep_min += 1440
            if arr_min is not None and dep_min is not None and dep_min < arr_min:
                dep_min += 1440

            last_val = dep_min if dep_min is not None else arr_min
            if last_val is not None:
                prev_cum = max(prev_cum, last_val)

            station_trains[scode].add(tnum)
            stop_dicts.append(
                {
                    "train_number": tnum,
                    "seq": seq,
                    "station_code": scode,
                    "arr_tod": arr_tod,
                    "dep_tod": dep_tod,
                    "arr_min": arr_min,
                    "dep_min": dep_min,
                    "day": raw_day + day_offset,
                }
            )

    for scode, tset in station_trains.items():
        if scode in station_rows:
            station_rows[scode]["train_count"] = len(tset)

    with SessionLocal() as db:
        db.bulk_insert_mappings(Station, list(station_rows.values()))
        db.bulk_insert_mappings(Train, list(train_rows.values()))
        db.bulk_insert_mappings(Stop, stop_dicts)
        db.commit()

    return len(station_rows), len(train_rows), len(stop_dicts)


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest DataMeet Indian Railways JSON files.")
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=BACKEND_DIR.parent / "data",
        help="Directory containing stations.json, trains.json, schedules.json",
    )
    args = parser.parse_args()
    n_st, n_tr, n_sp = ingest_data_dir(args.data_dir)
    logger.info("Ingest complete: stations=%d trains=%d stops=%d", n_st, n_tr, n_sp)


if __name__ == "__main__":
    main()
