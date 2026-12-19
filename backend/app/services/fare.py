"""Pluggable fare provider interface for RailYatra Split.

Version 1 provides illustrative distance-based INR estimates (clearly labeled
as estimates — NOT official IRCTC fares). An authorized IRCTC/partner fare
API can be plugged in later by implementing `FareProvider`.
"""

from __future__ import annotations

from typing import Protocol

# Illustrative base + per-km rates (INR) — verify exact fares on official IRCTC
_ESTIMATED_RATES: dict[str, tuple[float, float]] = {
    "SL": (125.0, 0.58),
    "CC": (210.0, 1.35),
    "3A": (460.0, 1.55),
    "2A": (660.0, 2.25),
    "1A": (1100.0, 3.80),
}


class FareProvider(Protocol):
    def get_fares(self, distance_km: float | None, classes: str) -> dict[str, int]:
        """Return class -> INR fare mapping."""


class EstimatedFareProvider:
    """Zero-cost illustrative estimator based on approximate track distance."""

    def get_fares(self, distance_km: float | None, classes: str) -> dict[str, int]:
        if not distance_km or distance_km <= 0:
            return {}
        avail = {c.strip().upper() for c in (classes or "").split("/") if c.strip()}
        target = avail if avail else set(_ESTIMATED_RATES.keys())
        fares: dict[str, int] = {}
        for cls in ("SL", "CC", "3A", "2A", "1A"):
            if cls in target:
                base, rate = _ESTIMATED_RATES[cls]
                raw = base + distance_km * rate
                fares[cls] = int(round(raw / 5.0) * 5)
        return fares


def estimate_approx_fares(distance_km: float | None, classes: str) -> dict[str, int]:
    """Convenience wrapper using the default illustrative fare provider."""
    return EstimatedFareProvider().get_fares(distance_km, classes)
