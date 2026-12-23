"""FastAPI application entry point for RailYatra Split."""

from __future__ import annotations

from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, PlainTextResponse, Response
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Station, Stop, Train
from app.schemas import (
    DATASET_NOTICE,
    RouteSearchResponse,
    StationSuggestResponse,
    TrainDetailOut,
    TrainStatusOut,
    TrainStopOut,
    TrainSuggestOut,
    TrainSuggestResponse,
)
from app.services.live_status import build_train_status
from app.services.router import find_routes, format_tod, haversine_km, suggest_stations

STATIC_DIR = Path(__file__).resolve().parent / "static"

app = FastAPI(
    title="RailYatra Split API",
    description="Indian Railways break-journey route finder and manual Tatkal checklist helper.",
    version="1.0.0",
)


@app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
def serve_home() -> FileResponse:
    """Serve the RailYatra Split web app without stale browser caching."""
    return FileResponse(
        STATIC_DIR / "index.html",
        headers={"Cache-Control": "no-cache, must-revalidate"},
    )


_ICON_ASSETS: dict[str, tuple[str, str]] = {
    "/favicon.ico": ("favicon.ico", "image/x-icon"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
    "/favicon-48x48.png": ("favicon-48x48.png", "image/png"),
    "/apple-touch-icon.png": ("apple-touch-icon.png", "image/png"),
    "/icon-192.png": ("icon-192.png", "image/png"),
    "/icon-512.png": ("icon-512.png", "image/png"),
    "/site.webmanifest": ("site.webmanifest", "application/manifest+json"),
    "/india.geojson": ("india.geojson", "application/geo+json"),
    "/BingSiteAuth.xml": ("BingSiteAuth.xml", "application/xml"),
}


def _make_asset_route(filename: str, media_type: str):
    def _serve() -> FileResponse:
        return FileResponse(
            STATIC_DIR / filename,
            media_type=media_type,
            headers={"Cache-Control": "public, max-age=604800"},
        )

    return _serve


for _route_path, (_fname, _mtype) in _ICON_ASSETS.items():
    app.add_api_route(
        _route_path,
        _make_asset_route(_fname, _mtype),
        methods=["GET", "HEAD"],
        include_in_schema=False,
    )


@app.api_route("/robots.txt", methods=["GET", "HEAD"], include_in_schema=False)
def robots_txt() -> PlainTextResponse:
    """Allow search engines and AI search crawlers to index the public site."""
    body = (
        "User-agent: *\n"
        "Allow: /\n\n"
        "User-agent: Googlebot\n"
        "Allow: /\n\n"
        "User-agent: Bingbot\n"
        "Allow: /\n\n"
        "User-agent: OAI-SearchBot\n"
        "Allow: /\n\n"
        "User-agent: GPTBot\n"
        "Allow: /\n\n"
        "User-agent: ChatGPT-User\n"
        "Allow: /\n\n"
        "User-agent: PerplexityBot\n"
        "Allow: /\n\n"
        "User-agent: ClaudeBot\n"
        "Allow: /\n\n"
        "User-agent: Google-Extended\n"
        "Allow: /\n\n"
        "Sitemap: https://railyatra-split.onrender.com/sitemap.xml\n"
    )
    return PlainTextResponse(body, headers={"Cache-Control": "public, max-age=86400"})


@app.api_route("/llms.txt", methods=["GET", "HEAD"], include_in_schema=False)
def llms_txt() -> FileResponse:
    """Serve concise Markdown summary for AI search crawlers and LLM agents."""
    return FileResponse(
        STATIC_DIR / "llms.txt",
        media_type="text/plain; charset=utf-8",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.api_route("/sitemap.xml", methods=["GET", "HEAD"], include_in_schema=False)
def sitemap_xml() -> Response:
    """Minimal XML sitemap for Google Search Console."""
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        "  <url>\n"
        "    <loc>https://railyatra-split.onrender.com/</loc>\n"
        "    <changefreq>weekly</changefreq>\n"
        "    <priority>1.0</priority>\n"
        "  </url>\n"
        "</urlset>\n"
    )
    return Response(
        content=xml,
        media_type="application/xml",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.api_route("/health", methods=["GET", "HEAD"])
def health(db: Session = Depends(get_db)) -> dict[str, object]:
    """Health check with loaded dataset counts."""
    return {
        "status": "ok",
        "stations": db.query(Station).count(),
        "trains": db.query(Train).count(),
        "stops": db.query(Stop).count(),
        "notice": DATASET_NOTICE,
    }


@app.get("/stations/suggest", response_model=StationSuggestResponse)
def stations_suggest(
    q: str = Query(default="", max_length=100),
    db: Session = Depends(get_db),
) -> StationSuggestResponse:
    """2-letter station code/name autocomplete ranked by junction size."""
    return StationSuggestResponse(query=q, suggestions=suggest_stations(db, q, limit=8))


@app.get("/routes/search", response_model=RouteSearchResponse)
def routes_search(
    from_code: str = Query(..., alias="from", min_length=1, max_length=16),
    to_code: str = Query(..., alias="to", min_length=1, max_length=16),
    min_buffer: int = Query(default=45, ge=15, le=360),
    max_buffer: int = Query(default=240, ge=30, le=720),
    exclude_passenger: bool = Query(default=False),
    travel_class: str = Query(default="", alias="class", max_length=8),
    journey_date: str = Query(default="", alias="date", max_length=10),
    db: Session = Depends(get_db),
) -> RouteSearchResponse:
    """Find direct trains and ranked 2-leg break-journey routes."""
    if min_buffer > max_buffer:
        raise HTTPException(status_code=400, detail="min_buffer cannot exceed max_buffer.")
    try:
        return find_routes(
            db,
            from_code=from_code,
            to_code=to_code,
            min_buffer=min_buffer,
            max_buffer=max_buffer,
            exclude_passenger=exclude_passenger,
            travel_class=travel_class or None,
            journey_date=journey_date or None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/trains/suggest", response_model=TrainSuggestResponse)
def trains_suggest(
    q: str = Query(default="", max_length=100),
    db: Session = Depends(get_db),
) -> TrainSuggestResponse:
    """Autocomplete trains by number or name (e.g., 12629 or Sampark Kranti)."""
    term = q.strip()
    if len(term) < 2:
        return TrainSuggestResponse(query=q, suggestions=[])
    rows = (
        db.query(Train)
        .filter(or_(Train.number.like(f"{term}%"), Train.name.ilike(f"%{term}%")))
        .order_by(Train.number.asc())
        .limit(10)
        .all()
    )
    return TrainSuggestResponse(
        query=q,
        suggestions=[
            TrainSuggestOut(
                number=t.number,
                name=t.name,
                from_code=t.from_code,
                to_code=t.to_code,
                train_type=t.train_type,
            )
            for t in rows
        ],
    )


@app.get("/trains/{train_number}", response_model=TrainDetailOut)
def train_detail(train_number: str, db: Session = Depends(get_db)) -> TrainDetailOut:
    """Return IRCTC-style stop schedule with halt durations and estimated cumulative distance."""
    train = db.query(Train).filter(Train.number == train_number.strip()).first()
    if train is None:
        raise HTTPException(status_code=404, detail="Train not found.")

    rows = (
        db.query(Stop, Station)
        .join(Station, Station.code == Stop.station_code)
        .filter(Stop.train_number == train.number)
        .order_by(Stop.seq.asc())
        .all()
    )

    # Compute cumulative Haversine distance and scale to official train.distance_km if known
    cum_hav: list[float] = []
    running = 0.0
    prev_lat, prev_lng = None, None
    for _, station in rows:
        if prev_lat is not None and station.lat is not None and station.lng is not None:
            seg = haversine_km(prev_lat, prev_lng, station.lat, station.lng)
            if seg is not None:
                running += seg
        if station.lat is not None and station.lng is not None:
            prev_lat, prev_lng = station.lat, station.lng
        cum_hav.append(running)

    scale = 1.0
    if train.distance_km and running > 0:
        scale = float(train.distance_km) / running

    n_rows = len(rows)
    stops_out: list[TrainStopOut] = []
    for idx, (st, station) in enumerate(rows):
        is_endpoint = idx == 0 or idx == n_rows - 1
        halt_min: int | None = None
        if not is_endpoint and st.arr_min is not None and st.dep_min is not None:
            diff = st.dep_min - st.arr_min
            if diff > 0:
                halt_min = diff
        is_halt = is_endpoint or (halt_min is not None and halt_min > 0)
        dist_est = int(round(cum_hav[idx] * scale)) if (running > 0 or idx == 0) else None
        stops_out.append(
            TrainStopOut(
                seq=st.seq,
                station_code=station.code,
                station_name=station.name,
                arr_time=format_tod(st.arr_tod),
                dep_time=format_tod(st.dep_tod),
                halt_min=halt_min,
                is_halt=is_halt,
                distance_km=dist_est,
                day=st.day,
                lat=station.lat,
                lng=station.lng,
            )
        )

    from_name = rows[0][1].name if rows else train.from_code
    to_name = rows[-1][1].name if rows else train.to_code
    return TrainDetailOut(
        number=train.number,
        name=train.name,
        train_type=train.train_type,
        from_code=train.from_code,
        from_name=from_name,
        to_code=train.to_code,
        to_name=to_name,
        distance_km=train.distance_km,
        duration_min=train.duration_min,
        classes=train.classes,
        stops=stops_out,
    )


@app.get("/trains/{train_number}/status", response_model=TrainStatusOut)
def train_status(
    train_number: str,
    at_min: int | None = Query(default=None, ge=0, le=10080),
    db: Session = Depends(get_db),
) -> TrainStatusOut:
    """Return live status (if RAPIDAPI_KEY is configured) or honest scheduled position."""
    status = build_train_status(db, train_number=train_number, at_min=at_min)
    if status is None:
        raise HTTPException(status_code=404, detail="Train not found.")
    return status
