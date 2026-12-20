"""Unit tests for time parsing, overnight wrap, and break-journey scoring."""

from __future__ import annotations

from app.services.router import (
    compute_transfer_wait,
    format_tod,
    score_break_journey,
)
from scripts.ingest import build_classes_str, parse_time_tod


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
