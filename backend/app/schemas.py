"""Pydantic response schemas for RailYatra Split."""

from __future__ import annotations

from pydantic import BaseModel, Field

DATASET_NOTICE = (
    "Powered by the open-source DataMeet Indian Railways community timetable snapshot. "
    "Always verify live timings and seat availability on official IRCTC / NTES before booking."
)


class StationOut(BaseModel):
    code: str
    name: str
    state: str = ""
    zone: str = ""
    lat: float | None = None
    lng: float | None = None
    train_count: int = 0


class StationSuggestResponse(BaseModel):
    query: str
    suggestions: list[StationOut]


class RouteStopPointOut(BaseModel):
    code: str
    name: str
    lat: float
    lng: float


class RouteLegOut(BaseModel):
    train_number: str
    train_name: str
    train_type: str = ""
    is_passenger: bool = False
    classes: str = ""
    from_code: str
    from_name: str
    from_lat: float | None = None
    from_lng: float | None = None
    to_code: str
    to_name: str
    to_lat: float | None = None
    to_lng: float | None = None
    dep_time: str
    arr_time: str
    dep_day: int
    arr_day: int
    duration_min: int
    stops_count: int
    distance_km: int | None = None
    approx_fares: dict[str, int] = Field(default_factory=dict)
    availability_status: str = "Verify on IRCTC"
    path: list[RouteStopPointOut] = Field(default_factory=list)


class BreakJourneyOut(BaseModel):
    hub: StationOut
    leg1: RouteLegOut
    leg2: RouteLegOut
    wait_min: int
    total_min: int
    total_distance_km: int | None = None
    approx_fares: dict[str, int] = Field(default_factory=dict)
    buffer_label: str  # "Safe Buffer" | "Tight Buffer"
    overnight_warning: bool = False
    score: float


class RouteSearchResponse(BaseModel):
    origin: StationOut
    destination: StationOut
    journey_date: str | None = None
    tatkal_open_date: str | None = None
    advance_open_date: str | None = None
    booking_status: str = ""
    min_buffer: int
    max_buffer: int
    direct: list[RouteLegOut] = Field(default_factory=list)
    splits: list[BreakJourneyOut] = Field(default_factory=list)
    notice: str = DATASET_NOTICE


class TrainStopOut(BaseModel):
    seq: int
    station_code: str
    station_name: str
    arr_time: str
    dep_time: str
    halt_min: int | None = None
    is_halt: bool = True
    distance_km: int | None = None
    day: int
    lat: float | None = None
    lng: float | None = None


class TrainSuggestOut(BaseModel):
    number: str
    name: str
    from_code: str
    to_code: str
    train_type: str = ""


class TrainSuggestResponse(BaseModel):
    query: str
    suggestions: list[TrainSuggestOut]


class TrainDetailOut(BaseModel):
    number: str
    name: str
    train_type: str
    from_code: str
    from_name: str = ""
    to_code: str
    to_name: str = ""
    distance_km: float | None = None
    duration_min: int | None = None
    classes: str
    stops: list[TrainStopOut]
    notice: str = DATASET_NOTICE


class LiveStopStatusOut(BaseModel):
    seq: int
    station_code: str
    station_name: str
    arr_time: str
    dep_time: str
    halt_min: int | None = None
    is_halt: bool = True
    distance_km: int | None = None
    day: int
    lat: float | None = None
    lng: float | None = None
    status: str  # "passed" | "at_station" | "upcoming"
    delay_min: int | None = None


class LivePositionOut(BaseModel):
    lat: float
    lng: float
    segment_progress: float = 0.0
    prev_code: str
    prev_name: str
    next_code: str
    next_name: str
    distance_done_km: int | None = None
    distance_left_km: int | None = None
    at_station: bool = False


class TrainStatusOut(BaseModel):
    number: str
    name: str
    train_type: str = ""
    from_code: str
    from_name: str = ""
    to_code: str
    to_name: str = ""
    distance_km: float | None = None
    total_span_min: int = 0
    elapsed_min: int = 0
    classes: str = ""
    source: str  # "scheduled_estimate" | "live_rapidapi"
    source_label: str
    is_live: bool = False
    delay_min: int | None = None
    checked_at_ist: str
    status_summary: str
    position: LivePositionOut | None = None
    stops: list[LiveStopStatusOut]
    provider_configured: bool = False
    note: str = DATASET_NOTICE
