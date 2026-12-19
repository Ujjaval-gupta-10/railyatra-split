"""Pluggable seat-availability provider interface.

Version 1 uses schedule-only routing from the open DataMeet dataset.
An authorized IRCTC/partner API provider can be plugged in later by
implementing `AvailabilityProvider`.
"""

from __future__ import annotations

from typing import Protocol


class AvailabilityProvider(Protocol):
    def get_status(self, train_number: str, from_code: str, to_code: str) -> str:
        """Return human-readable seat status label."""


class ScheduleOnlyProvider:
    """Default zero-cost provider reminding users to verify live seats on IRCTC."""

    def get_status(self, train_number: str, from_code: str, to_code: str) -> str:
        return "Verify live seats on IRCTC"
