"""Break-journey graph routing engine (Direct + ranked 2-leg A -> B -> C routes)."""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import and_, or_
from sqlalchemy.orm import Session, aliased

from app.models import Station, Stop, Train
from app.schemas import (
    BreakJourneyOut,
    RouteLegOut,
    RouteSearchResponse,
    RouteStopPointOut,
    StationOut,
)
from app.services.availability import AvailabilityProvider, ScheduleOnlyProvider
from app.services.fare import estimate_approx_fares


def has_travel_class(train_classes: str, travel_class: str | None) -> bool:
    """Return True if no class filter is requested or train includes the requested class."""
    if not travel_class or not travel_class.strip():
        return True
    req = travel_class.strip().upper()
    if not train_classes or not train_classes.strip():
        return False
    return req in {c.strip().upper() for c in train_classes.split("/") if c.strip()}


def is_passenger_train(train: Train) -> bool:
    """Return True if train is a slow Passenger / MEMU / DEMU service."""
    ttype = (train.train_type or "").strip().upper()
    tname = (train.name or "").strip().lower()
    if ttype in {"PASS", "MEMU", "DEMU", "SUB"}:
        return True
    return any(tok in tname for tok in ("passenger", "memu", "demu", "local"))


def _load_leg_path(
    db: Session, train_number: str, seq_from: int, seq_to: int
) -> list[RouteStopPointOut]:
    """Load ordered geospatial coordinates for intermediate stops of a train leg."""
    rows = (
        db.query(Stop.seq, Station.code, Station.name, Station.lat, Station.lng)
        .join(Station, Station.code == Stop.station_code)
        .filter(
            Stop.train_number == train_number,
            Stop.seq >= seq_from,
            Stop.seq <= seq_to,
            Station.lat.isnot(None),
            Station.lng.isnot(None),
        )
        .order_by(Stop.seq.asc())
        .all()
    )
    return [
        RouteStopPointOut(code=code, name=name, lat=float(lat), lng=float(lng))
        for _, code, name, lat, lng in rows
    ]


_IST = timezone(timedelta(hours=5, minutes=30))


def compute_booking_dates(
    journey_date_str: str | None,
    today_ist: date | None = None,
) -> tuple[str | None, str | None, str | None, str]:
    """Compute Tatkal (1d prior) and General ARP (60d prior) dates for a journey date."""
    if not journey_date_str or not journey_date_str.strip():
        return None, None, None, ""
    try:
        j_date = date.fromisoformat(journey_date_str.strip())
    except ValueError as exc:
        raise ValueError("Invalid date format. Use YYYY-MM-DD.") from exc

    today = today_ist or datetime.now(_IST).date()
    tatkal = j_date - timedelta(days=1)
    advance = j_date - timedelta(days=60)

    if j_date < today:
        status = "Past date selected"
    elif j_date == today:
        status = "Same-day journey"
    elif j_date == today + timedelta(days=1):
        status = "Tatkal window today (10 AM AC / 11 AM SL)"
    elif today >= advance:
        status = f"General open · Tatkal opens {tatkal.strftime('%d %b')}"
    else:
        status = f"General opens {advance.strftime('%d %b %Y')}"

    return j_date.isoformat(), tatkal.isoformat(), advance.isoformat(), status


def haversine_km(lat1: float | None, lng1: float | None, lat2: float | None, lng2: float | None) -> float | None:
    """Return great-circle distance in km between two coordinates, or None if missing."""
    if None in (lat1, lng1, lat2, lng2):
        return None
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return r * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def format_tod(tod: int | None) -> str:
    """Format minutes since midnight (0..1439) as HH:MM."""
    if tod is None:
        return "--:--"
    hh, mm = divmod(int(tod) % 1440, 60)
    return f"{hh:02d}:{mm:02d}"


def _leg_duration(dep_min: int | None, arr_min: int | None, dep_tod: int | None, arr_tod: int | None) -> int:
    if dep_min is not None and arr_min is not None and arr_min >= dep_min:
        return int(arr_min - dep_min)
    if dep_tod is not None and arr_tod is not None:
        diff = (int(arr_tod) - int(dep_tod)) % 1440
        return diff if diff > 0 else 60
    return 0


def compute_transfer_wait(arr_tod: int | None, dep_tod: int | None) -> int | None:
    """Compute circular daily layover wait (0..1439 min) between leg 1 arrival and leg 2 departure."""
    if arr_tod is None or dep_tod is None:
        return None
    return (int(dep_tod) - int(arr_tod)) % 1440


def is_awkward_overnight(arr_tod: int | None) -> bool:
    """Flag transfer arrivals between 00:30 and 04:30 AM."""
    if arr_tod is None:
        return False
    m = int(arr_tod) % 1440
    return 30 <= m <= 270


def score_break_journey(
    leg1_dur: int,
    leg2_dur: int,
    wait_min: int,
    arr_tod: int | None,
    detour_ratio: float = 1.0,
) -> tuple[float, str, bool]:
    """Return (rank_score, buffer_label, overnight_warning). Lower score is better."""
    risk_penalty = 0.0
    if wait_min < 60:
        risk_penalty += 45.0
        buffer_label = "Tight Buffer"
    elif wait_min < 90:
        risk_penalty += 15.0
        buffer_label = "Tight Buffer"
    else:
        buffer_label = "Safe Buffer"

    overnight = is_awkward_overnight(arr_tod)
    if overnight:
        risk_penalty += 60.0

    # Strongly penalize geographic detours (e.g., routing Bihar->Bihar via Maharashtra)
    if detour_ratio > 1.15:
        risk_penalty += (detour_ratio - 1.15) * 240.0

    total_min = leg1_dur + wait_min + leg2_dur
    return round(total_min + risk_penalty, 1), buffer_label, overnight


def _station_to_out(st: Station) -> StationOut:
    return StationOut(
        code=st.code,
        name=st.name,
        state=st.state,
        zone=st.zone,
        lat=st.lat,
        lng=st.lng,
        train_count=st.train_count,
    )


def _build_leg(
    train: Train,
    from_st: Station,
    to_st: Station,
    s_from: Stop,
    s_to: Stop,
    avail: AvailabilityProvider,
) -> RouteLegOut:
    dur = _leg_duration(s_from.dep_min, s_to.arr_min, s_from.dep_tod, s_to.arr_tod)
    raw_hav = haversine_km(from_st.lat, from_st.lng, to_st.lat, to_st.lng)
    # Approximate railway track distance (~1.22x straight-line distance)
    est_km = int(round(raw_hav * 1.22)) if raw_hav is not None else None
    return RouteLegOut(
        train_number=train.number,
        train_name=train.name,
        train_type=train.train_type,
        is_passenger=is_passenger_train(train),
        classes=train.classes,
        from_code=from_st.code,
        from_name=from_st.name,
        from_lat=from_st.lat,
        from_lng=from_st.lng,
        to_code=to_st.code,
        to_name=to_st.name,
        to_lat=to_st.lat,
        to_lng=to_st.lng,
        dep_time=format_tod(s_from.dep_tod),
        arr_time=format_tod(s_to.arr_tod),
        dep_day=s_from.day,
        arr_day=s_to.day,
        duration_min=dur,
        stops_count=max(1, s_to.seq - s_from.seq),
        distance_km=est_km,
        approx_fares=estimate_approx_fares(est_km, train.classes),
        availability_status=avail.get_status(train.number, from_st.code, to_st.code),
    )


def suggest_stations(db: Session, query: str, limit: int = 8) -> list[StationOut]:
    """Fast station code/name autocomplete ranked by major junction train_count."""
    q = query.strip()
    if len(q) < 2:
        return []
    q_up = q.upper()
    q_low = q.lower()

    rows = (
        db.query(Station)
        .filter(
            or_(
                Station.code.like(f"{q_up}%"),
                Station.name.ilike(f"%{q}%"),
            )
        )
        .order_by(Station.train_count.desc())
        .limit(60)
        .all()
    )

    def _rank(st: Station) -> tuple[int, int, str]:
        if st.code == q_up:
            tier = 0
        elif st.code.startswith(q_up):
            tier = 1
        elif st.name.lower().startswith(q_low):
            tier = 2
        else:
            tier = 3
        return (tier, -st.train_count, st.name)

    rows.sort(key=_rank)
    return [_station_to_out(st) for st in rows[:limit]]


def find_routes(
    db: Session,
    from_code: str,
    to_code: str,
    min_buffer: int = 45,
    max_buffer: int = 240,
    max_direct: int = 12,
    max_splits: int = 12,
    exclude_passenger: bool = False,
    travel_class: str | None = None,
    journey_date: str | None = None,
    avail: AvailabilityProvider | None = None,
) -> RouteSearchResponse:
    """Compute direct trains and ranked 2-leg break-journey routes A -> B -> C."""
    j_iso, tatkal_iso, adv_iso, booking_status = compute_booking_dates(journey_date)
    provider = avail or ScheduleOnlyProvider()
    src = db.query(Station).filter(Station.code == from_code.upper().strip()).first()
    dst = db.query(Station).filter(Station.code == to_code.upper().strip()).first()
    if src is None or dst is None:
        raise ValueError("Invalid origin or destination station code.")
    if src.code == dst.code:
        raise ValueError("Origin and destination stations must be different.")

    # 1. Direct trains A -> C
    s_a = aliased(Stop)
    s_c = aliased(Stop)
    direct_rows = (
        db.query(Train, s_a, s_c)
        .join(s_a, s_a.train_number == Train.number)
        .join(s_c, s_c.train_number == Train.number)
        .filter(
            s_a.station_code == src.code,
            s_c.station_code == dst.code,
            s_a.seq < s_c.seq,
            s_a.dep_tod.isnot(None),
            s_c.arr_tod.isnot(None),
        )
        .all()
    )
    direct_legs = [
        _build_leg(tr, src, dst, sa, sc, provider)
        for tr, sa, sc in direct_rows
        if has_travel_class(tr.classes, travel_class)
        and not (exclude_passenger and is_passenger_train(tr))
    ]
    direct_legs.sort(key=lambda leg: (leg.duration_min or 9999, leg.dep_time))
    direct_legs = direct_legs[:max_direct]

    # 2. Forward reach: A -> B (all trains leaving A, stopping downstream at B)
    leg1_src = aliased(Stop)
    leg1_hub = aliased(Stop)
    leg1_rows = (
        db.query(Train, leg1_src, leg1_hub, Station)
        .join(leg1_src, leg1_src.train_number == Train.number)
        .join(leg1_hub, leg1_hub.train_number == Train.number)
        .join(Station, Station.code == leg1_hub.station_code)
        .filter(
            leg1_src.station_code == src.code,
            leg1_hub.seq > leg1_src.seq,
            leg1_hub.station_code != dst.code,
            leg1_src.dep_tod.isnot(None),
            leg1_hub.arr_tod.isnot(None),
        )
        .all()
    )
    forward_by_hub: dict[str, list[tuple[Train, Stop, Stop, Station]]] = {}
    for tr, s_orig, s_hub, st_hub in leg1_rows:
        forward_by_hub.setdefault(st_hub.code, []).append((tr, s_orig, s_hub, st_hub))

    if not forward_by_hub:
        return RouteSearchResponse(
            origin=_station_to_out(src),
            destination=_station_to_out(dst),
            journey_date=j_iso,
            tatkal_open_date=tatkal_iso,
            advance_open_date=adv_iso,
            booking_status=booking_status,
            min_buffer=min_buffer,
            max_buffer=max_buffer,
            direct=direct_legs,
            splits=[],
        )

    # Prune candidate hubs using a geographic corridor ellipse (prevents absurd detours
    # like routing DBG -> RXL via Bhusaval or Lucknow just because they have more trains).
    total_km = haversine_km(src.lat, src.lng, dst.lat, dst.lng)
    max_detour = 1.95 if (total_km and total_km < 250) else 1.75
    min_hub_km = max(50.0, total_km * 0.12) if (total_km and total_km >= 200) else 15.0

    hub_detours: dict[str, float] = {}
    scored_hubs: list[tuple[float, str]] = []
    for code, entries in forward_by_hub.items():
        st_hub = entries[0][3]
        if total_km and total_km > 1.0:
            d_orig = haversine_km(src.lat, src.lng, st_hub.lat, st_hub.lng)
            d_dst = haversine_km(st_hub.lat, st_hub.lng, dst.lat, dst.lng)
            if d_orig is None or d_dst is None:
                continue
            if d_orig < min_hub_km or d_dst < min_hub_km:
                continue
            detour = (d_orig + d_dst) / total_km
            if detour > max_detour:
                continue
            hub_detours[code] = detour
            # Favor connected hubs closely aligned along the A -> C corridor
            hub_score = (st_hub.train_count + 1) / (detour ** 3)
            scored_hubs.append((hub_score, code))
        else:
            hub_detours[code] = 1.0
            scored_hubs.append((float(st_hub.train_count), code))

    scored_hubs.sort(key=lambda x: -x[0])
    hub_candidates = [code for _, code in scored_hubs[:80]]

    if not hub_candidates:
        return RouteSearchResponse(
            origin=_station_to_out(src),
            destination=_station_to_out(dst),
            journey_date=j_iso,
            tatkal_open_date=tatkal_iso,
            advance_open_date=adv_iso,
            booking_status=booking_status,
            min_buffer=min_buffer,
            max_buffer=max_buffer,
            direct=direct_legs,
            splits=[],
        )

    # 3. Backward reach: B -> C (all trains arriving C, stopping earlier at candidate hub B)
    leg2_hub = aliased(Stop)
    leg2_dst = aliased(Stop)
    leg2_rows = (
        db.query(Train, leg2_hub, leg2_dst)
        .join(leg2_hub, leg2_hub.train_number == Train.number)
        .join(leg2_dst, leg2_dst.train_number == Train.number)
        .filter(
            and_(
                leg2_hub.station_code.in_(hub_candidates),
                leg2_dst.station_code == dst.code,
                leg2_hub.seq < leg2_dst.seq,
                leg2_hub.dep_tod.isnot(None),
                leg2_dst.arr_tod.isnot(None),
            )
        )
        .all()
    )

    candidates: list[BreakJourneyOut] = []
    # Cap per hub so a single mega-junction doesn't dominate all results
    best_per_hub: dict[str, tuple[BreakJourneyOut, tuple[int, int, int, int]]] = {}
    min_direct_dur = min((d.duration_min for d in direct_legs if d.duration_min > 0), default=0)
    if min_direct_dur >= 240 or (total_km and total_km >= 350):
        min_leg_min = 60
    else:
        min_leg_min = 25

    for tr2, s_hub2, s_dst2 in leg2_rows:
        if exclude_passenger and is_passenger_train(tr2):
            continue
        if not has_travel_class(tr2.classes, travel_class):
            continue
        hub_code = s_hub2.station_code
        detour = hub_detours.get(hub_code, 1.0)
        for tr1, s_orig1, s_hub1, st_hub in forward_by_hub.get(hub_code, []):
            if tr1.number == tr2.number:
                continue
            if exclude_passenger and is_passenger_train(tr1):
                continue
            if not has_travel_class(tr1.classes, travel_class):
                continue
            wait_min = compute_transfer_wait(s_hub1.arr_tod, s_hub2.dep_tod)
            if wait_min is None or not (min_buffer <= wait_min <= max_buffer):
                continue

            dur1 = _leg_duration(s_orig1.dep_min, s_hub1.arr_min, s_orig1.dep_tod, s_hub1.arr_tod)
            dur2 = _leg_duration(s_hub2.dep_min, s_dst2.arr_min, s_hub2.dep_tod, s_dst2.arr_tod)
            if dur1 < min_leg_min or dur2 < min_leg_min:
                continue

            score, buf_label, overnight = score_break_journey(
                dur1, dur2, wait_min, s_hub1.arr_tod, detour_ratio=detour
            )
            prev = best_per_hub.get(hub_code)
            if prev is None or score < prev[0].score:
                leg1_out = _build_leg(tr1, src, st_hub, s_orig1, s_hub1, provider)
                leg2_out = _build_leg(tr2, st_hub, dst, s_hub2, s_dst2, provider)
                total_dist = (
                    (leg1_out.distance_km + leg2_out.distance_km)
                    if (leg1_out.distance_km is not None and leg2_out.distance_km is not None)
                    else None
                )
                combined_fares: dict[str, int] = {}
                for cls in ("SL", "CC", "3A", "2A", "1A"):
                    if cls in leg1_out.approx_fares and cls in leg2_out.approx_fares:
                        combined_fares[cls] = leg1_out.approx_fares[cls] + leg2_out.approx_fares[cls]
                best_per_hub[hub_code] = (
                    BreakJourneyOut(
                        hub=_station_to_out(st_hub),
                        leg1=leg1_out,
                        leg2=leg2_out,
                        wait_min=wait_min,
                        total_min=dur1 + wait_min + dur2,
                        total_distance_km=total_dist,
                        approx_fares=combined_fares,
                        buffer_label=buf_label,
                        overnight_warning=overnight,
                        score=score,
                    ),
                    (s_orig1.seq, s_hub1.seq, s_hub2.seq, s_dst2.seq),
                )

    top_pairs = sorted(best_per_hub.values(), key=lambda pair: pair[0].score)[:max_splits]
    for sp, (seq1a, seq1b, seq2a, seq2b) in top_pairs:
        sp.leg1.path = _load_leg_path(db, sp.leg1.train_number, seq1a, seq1b)
        sp.leg2.path = _load_leg_path(db, sp.leg2.train_number, seq2a, seq2b)
        candidates.append(sp)
    return RouteSearchResponse(
        origin=_station_to_out(src),
        destination=_station_to_out(dst),
        journey_date=j_iso,
        tatkal_open_date=tatkal_iso,
        advance_open_date=adv_iso,
        booking_status=booking_status,
        min_buffer=min_buffer,
        max_buffer=max_buffer,
        direct=direct_legs,
        splits=candidates,
    )
