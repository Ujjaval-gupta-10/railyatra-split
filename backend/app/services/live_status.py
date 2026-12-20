"""Live / scheduled train position tracking service for RailYatra Split.

Provides a pluggable `LiveStatusProvider` interface matching `fare.py` and
`availability.py`:
- Default (`SchedulePositionProvider`): zero-cost, zero-key position computed
  along the train's real intermediate-stop coordinates using the IST clock.
  Always labeled honestly as a scheduled estimate (no live delay).
- Optional (`RapidApiLiveStatusProvider`): activated automatically when
  `RAPIDAPI_KEY` and `RAPIDAPI_LIVE_URL` (plus optional `RAPIDAPI_HOST`) are
  configured as environment variables. Responses are TTL-cached in memory so
  free-tier quota is preserved. Falls back cleanly to the scheduled estimate on
  errors or quota limits.
"""

from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

import httpx
from sqlalchemy.orm import Session

from app.models import Station, Stop, Train
from app.schemas import LivePositionOut, LiveStopStatusOut, TrainStatusOut
from app.services.router import format_tod, haversine_km

_IST = timezone(timedelta(hours=5, minutes=30))
_CACHE_TTL_SEC = 120.0
_live_cache: dict[str, tuple[float, dict[str, Any]]] = {}


class LiveStatusProvider(Protocol):
    def fetch_live(self, train_number: str) -> dict[str, Any] | None:
        """Return normalized live status dict or None when unavailable."""


def _now_ist() -> datetime:
    return datetime.now(_IST)


def is_rapidapi_configured() -> bool:
    return bool(os.getenv("RAPIDAPI_KEY", "").strip() and os.getenv("RAPIDAPI_LIVE_URL", "").strip())


def fetch_rapidapi_live(train_number: str) -> dict[str, Any] | None:
    """Fetch optional live status via RapidAPI with in-memory TTL caching."""
    api_key = os.getenv("RAPIDAPI_KEY", "").strip()
    url_template = os.getenv("RAPIDAPI_LIVE_URL", "").strip()
    api_host = os.getenv("RAPIDAPI_HOST", "").strip()
    if not api_key or not url_template:
        return None

    key = train_number.strip()
    now_mono = time.monotonic()
    cached = _live_cache.get(key)
    if cached and (now_mono - cached[0]) < _CACHE_TTL_SEC:
        return cached[1]

    url = url_template.replace("{train_number}", key)
    headers = {"X-RapidAPI-Key": api_key}
    if api_host:
        headers["X-RapidAPI-Host"] = api_host

    try:
        resp = httpx.get(url, headers=headers, timeout=6.0)
        if resp.status_code != 200:
            return None
        payload = resp.json()
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            return None
        current_code = str(
            data.get("current_station_code")
            or data.get("current_station")
            or data.get("station_code")
            or ""
        ).strip().upper()
        delay_raw = data.get("delay") if data.get("delay") is not None else data.get("delay_min")
        delay_min: int | None = None
        if isinstance(delay_raw, (int, float)):
            delay_min = int(delay_raw)
        elif isinstance(delay_raw, str) and delay_raw.lstrip("-").isdigit():
            delay_min = int(delay_raw)
        note = str(data.get("status_note") or data.get("status") or "").strip()
        if not current_code and not note:
            return None
        normalized = {
            "current_station_code": current_code,
            "delay_min": delay_min,
            "status_note": note,
        }
        _live_cache[key] = (now_mono, normalized)
        return normalized
    except Exception:
        return None


def _compute_cum_distances(rows: list[tuple[Stop, Station]], official_km: float | None) -> list[int | None]:
    cum_hav: list[float] = []
    running = 0.0
    prev_lat: float | None = None
    prev_lng: float | None = None
    for _, station in rows:
        if prev_lat is not None and station.lat is not None and station.lng is not None:
            seg = haversine_km(prev_lat, prev_lng, station.lat, station.lng)
            if seg is not None:
                running += seg
        if station.lat is not None and station.lng is not None:
            prev_lat, prev_lng = station.lat, station.lng
        cum_hav.append(running)

    scale = 1.0
    if official_km and running > 0:
        scale = float(official_km) / running

    return [int(round(cum_hav[i] * scale)) if (running > 0 or i == 0) else None for i in range(len(rows))]


def _stop_abs_times(st: Stop, prev_t: int) -> tuple[int, int]:
    """Return monotonic (abs_arr, abs_dep) minutes from Day 1 00:00."""
    arr = st.arr_min if st.arr_min is not None else st.dep_min
    dep = st.dep_min if st.dep_min is not None else st.arr_min
    if arr is None:
        arr = prev_t
    if dep is None:
        dep = arr
    if arr < prev_t:
        arr = prev_t
    if dep < arr:
        dep = arr
    return arr, dep


def build_train_status(
    db: Session,
    train_number: str,
    *,
    at_min: int | None = None,
    now_ist: datetime | None = None,
) -> TrainStatusOut | None:
    """Compute scheduled (or live RapidAPI when configured) train position and timeline."""
    train = db.query(Train).filter(Train.number == train_number.strip()).first()
    if train is None:
        return None

    rows: list[tuple[Stop, Station]] = (
        db.query(Stop, Station)
        .join(Station, Station.code == Stop.station_code)
        .filter(Stop.train_number == train.number)
        .order_by(Stop.seq.asc())
        .all()
    )
    if not rows:
        return None

    ist_dt = now_ist or _now_ist()
    checked_str = ist_dt.strftime("%H:%M IST")
    now_tod = ist_dt.hour * 60 + ist_dt.minute

    dists = _compute_cum_distances(rows, train.distance_km)
    n = len(rows)

    abs_times: list[tuple[int, int]] = []
    cursor = 0
    for st, _ in rows:
        a, d = _stop_abs_times(st, cursor)
        abs_times.append((a, d))
        cursor = d

    origin_dep = abs_times[0][1]
    dest_arr = abs_times[-1][0]
    total_span = max(0, dest_arr - origin_dep)

    provider_ok = is_rapidapi_configured()
    live_data = fetch_rapidapi_live(train.number) if (provider_ok and at_min is None) else None

    # Determine elapsed minutes along the train's active run
    if at_min is not None:
        elapsed = max(0, min(int(at_min), total_span))
        is_preview = True
    else:
        origin_tod = origin_dep % 1440
        elapsed = (now_tod - origin_tod) % 1440
        if total_span > 0 and elapsed > total_span:
            elapsed = total_span
        is_preview = False

    query_abs = origin_dep + elapsed
    live_idx: int | None = None
    if live_data and live_data.get("current_station_code"):
        cc = live_data["current_station_code"]
        for i, (_, station) in enumerate(rows):
            if station.code.upper() == cc:
                live_idx = i
                query_abs = abs_times[i][0]
                elapsed = max(0, query_abs - origin_dep)
                break

    # Find exact active segment or docked station
    prev_idx = 0
    next_idx = min(1, n - 1)
    at_station = False
    seg_progress = 0.0

    if live_idx is not None:
        prev_idx = live_idx
        next_idx = live_idx
        at_station = True
        seg_progress = 0.0
    elif query_abs <= abs_times[0][1]:
        prev_idx = 0
        next_idx = 0
        at_station = True
        seg_progress = 0.0
    elif query_abs >= abs_times[-1][0]:
        prev_idx = n - 1
        next_idx = n - 1
        at_station = True
        seg_progress = 1.0
    else:
        for i in range(n - 1):
            a_i, d_i = abs_times[i]
            a_next, _ = abs_times[i + 1]
            if a_i <= query_abs <= d_i:
                prev_idx = i
                next_idx = i
                at_station = True
                seg_progress = 0.0
                break
            if d_i < query_abs < a_next:
                prev_idx = i
                next_idx = i + 1
                at_station = False
                span = max(1, a_next - d_i)
                seg_progress = round((query_abs - d_i) / span, 4)
                break

    stops_out: list[LiveStopStatusOut] = []
    for idx, (st, station) in enumerate(rows):
        is_endpoint = idx == 0 or idx == n - 1
        halt_min: int | None = None
        if not is_endpoint and st.arr_min is not None and st.dep_min is not None:
            diff = st.dep_min - st.arr_min
            if diff > 0:
                halt_min = diff
        is_halt = is_endpoint or (halt_min is not None and halt_min > 0)

        if at_station:
            if idx < prev_idx:
                st_status = "passed"
            elif idx == prev_idx:
                st_status = "at_station"
            else:
                st_status = "upcoming"
        else:
            st_status = "passed" if idx <= prev_idx else "upcoming"

        stops_out.append(
            LiveStopStatusOut(
                seq=st.seq,
                station_code=station.code,
                station_name=station.name,
                arr_time=format_tod(st.arr_tod),
                dep_time=format_tod(st.dep_tod),
                halt_min=halt_min,
                is_halt=is_halt,
                distance_km=dists[idx],
                day=st.day,
                lat=station.lat,
                lng=station.lng,
                status=st_status,
                delay_min=live_data.get("delay_min") if (live_data and idx >= prev_idx) else None,
            )
        )

    # Interpolate position between prev_idx and next_idx coordinates
    prev_st = rows[prev_idx][1]
    next_st = rows[next_idx][1]
    position: LivePositionOut | None = None
    if prev_st.lat is not None and prev_st.lng is not None:
        if next_st.lat is not None and next_st.lng is not None and not at_station:
            lat = round(prev_st.lat + (next_st.lat - prev_st.lat) * seg_progress, 5)
            lng = round(prev_st.lng + (next_st.lng - prev_st.lng) * seg_progress, 5)
        else:
            lat = round(prev_st.lat, 5)
            lng = round(prev_st.lng, 5)

        total_d = dists[-1]
        d_prev = dists[prev_idx] or 0
        d_next = dists[next_idx] if dists[next_idx] is not None else d_prev
        est_done = int(round(d_prev + (d_next - d_prev) * seg_progress)) if total_d is not None else None
        est_left = max(0, total_d - est_done) if (total_d is not None and est_done is not None) else None

        position = LivePositionOut(
            lat=lat,
            lng=lng,
            segment_progress=seg_progress,
            prev_code=prev_st.code,
            prev_name=prev_st.name,
            next_code=next_st.code,
            next_name=next_st.name,
            distance_done_km=est_done,
            distance_left_km=est_left,
            at_station=at_station,
        )

    if live_data:
        source = "live_rapidapi"
        source_label = "Live (RapidAPI)"
        is_live = True
        delay_val = live_data.get("delay_min")
        summary = live_data.get("status_note") or f"At {prev_st.name} ({prev_st.code})"
        note = "Live status fetched via configured RapidAPI provider (cached up to 120s)."
    else:
        source = "scheduled_estimate"
        source_label = "Preview along route" if is_preview else "Scheduled position (no live delay)"
        is_live = False
        delay_val = None
        if at_station:
            dep_lbl = format_tod(rows[prev_idx][0].dep_tod)
            summary = f"At {prev_st.name} ({prev_st.code})" + (
                f" · Dep {dep_lbl}" if prev_idx < n - 1 else " · Destination"
            )
        else:
            summary = f"Between {prev_st.name} ({prev_st.code}) & {next_st.name} ({next_st.code})"
        note = (
            "Estimated from the DataMeet schedule snapshot and IST clock (no live delay feed). "
            "Use 'I'm on this train (GPS)' for phone-side tracking or verify live status on NTES."
        )
        if provider_ok and at_min is None:
            note = "Configured live API did not return data — showing scheduled position. Verify on NTES."

    return TrainStatusOut(
        number=train.number,
        name=train.name,
        train_type=train.train_type,
        from_code=train.from_code,
        from_name=rows[0][1].name,
        to_code=train.to_code,
        to_name=rows[-1][1].name,
        distance_km=train.distance_km,
        total_span_min=total_span,
        elapsed_min=elapsed,
        classes=train.classes,
        source=source,
        source_label=source_label,
        is_live=is_live,
        delay_min=delay_val,
        checked_at_ist=checked_str,
        status_summary=summary,
        position=position,
        stops=stops_out,
        provider_configured=provider_ok,
        note=note,
    )
