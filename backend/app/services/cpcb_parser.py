"""Turn raw data.gov.in rows into clean Station / pollutant objects.

The dataset is "long format": one row per (station, pollutant). A live row
(field names confirmed by testing the real API) looks like this:

    country="India", state="Bihar", city="Gaya",
    station="Kareemganj, Gaya - BSPCB",
    last_update="19-12-2026 01:00:00",
    latitude="24.792403", longitude="84.992416",
    pollutant_id="OZONE",
    min_value="18", max_value="22", avg_value="20"

Things worth knowing:
  * All values arrive as text ("20", not 20).
  * The live rows have NO unit field. We never invent one: `unit` stays None
    unless a row explicitly carries one.
  * Older / third-party descriptions of this dataset used the names
    `pollutant_min`, `pollutant_max`, `pollutant_avg` and `pollutant_unit`.
    Those are still accepted as fallbacks, so either format parses.

Every field is read defensively. Nothing here ever invents a number: a
missing or unusable value stays None.
"""

import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Iterable

# India has no daylight saving time, so a fixed +05:30 offset is enough and
# avoids needing timezone databases (which Windows lacks by default).
# ASSUMPTION: `last_update` is in IST. The dataset does not say so explicitly.
IST = timezone(timedelta(hours=5, minutes=30))

# Response key -> display label. The first six keys match the frontend's
# `pollutantInfo` list in app.jsx, so the UI can use them as-is later.
POLLUTANT_LABELS = {
    "pm2_5": "PM2.5",
    "pm10": "PM10",
    "carbon_monoxide": "CO",
    "nitrogen_dioxide": "NO₂",
    "sulphur_dioxide": "SO₂",
    "ozone": "O₃",
    "ammonia": "NH₃",  # only returned if the feed contains it
}

# These six are always present in the API response (value null if missing).
CORE_POLLUTANTS = (
    "pm2_5",
    "pm10",
    "carbon_monoxide",
    "nitrogen_dioxide",
    "sulphur_dioxide",
    "ozone",
)

# Spellings seen in feeds, after normalising (upper-case, punctuation removed).
_POLLUTANT_ALIASES = {
    "PM25": "pm2_5",
    "PM10": "pm10",
    "CO": "carbon_monoxide",
    "NO2": "nitrogen_dioxide",
    "SO2": "sulphur_dioxide",
    "O3": "ozone",
    "OZONE": "ozone",
    "NH3": "ammonia",
}

# Text values that really mean "no data".
_MISSING_TEXT = {"", "na", "n/a", "nan", "null", "none", "-", "--"}

# Field names for the numbers, most-preferred first. The first three are what
# the live API returns; the `pollutant_*` names are older aliases we still accept.
_AVG_FIELDS = ("avg_value", "pollutant_avg")
_MIN_FIELDS = ("min_value", "pollutant_min")
_MAX_FIELDS = ("max_value", "pollutant_max")
# The live API gives no unit. These names are only used if a row carries one.
_UNIT_FIELDS = ("pollutant_unit", "unit")

_TIMESTAMP_FORMATS = (
    "%d-%m-%Y %H:%M:%S",  # the format seen in live rows
    "%d-%m-%Y %H:%M",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
)


# --------------------------------------------------------------------------
# Data containers
# --------------------------------------------------------------------------

@dataclass
class PollutantRecord:
    """One pollutant's numbers at one station."""

    key: str
    label: str
    average: float | None
    minimum: float | None
    maximum: float | None
    unit: str | None
    observed_at: datetime | None

    def quality_flags(self) -> list[str]:
        """Cheap sanity checks. Flags are informational; values are kept."""
        flags = []
        if (
            self.minimum is not None
            and self.maximum is not None
            and self.minimum > self.maximum
        ):
            flags.append("min_greater_than_max")
        if self.average is not None and (
            (self.minimum is not None and self.average < self.minimum)
            or (self.maximum is not None and self.average > self.maximum)
        ):
            flags.append("average_outside_min_max")
        return flags


@dataclass
class Station:
    name: str
    city: str | None
    state: str | None
    latitude: float | None
    longitude: float | None
    pollutants: dict[str, PollutantRecord] = field(default_factory=dict)

    @property
    def has_coordinates(self) -> bool:
        return self.latitude is not None and self.longitude is not None


@dataclass
class ParseResult:
    stations: list[Station]
    rows_skipped: int  # rows we could not use at all
    unrecognised_pollutant_ids: set[str]  # e.g. {"PB"}: ignored, but reported


# --------------------------------------------------------------------------
# Small value parsers (all return None instead of guessing)
# --------------------------------------------------------------------------

def _clean_text(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return None if text.lower() in _MISSING_TEXT else text


def _to_float(value) -> float | None:
    """Convert to a finite float, or None. Negative numbers are allowed."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        text = str(value).strip()
        if text.lower() in _MISSING_TEXT:
            return None
        try:
            number = float(text.replace(",", ""))
        except ValueError:
            return None
    return number if math.isfinite(number) else None


def parse_number(value) -> float | None:
    """Parse a pollutant concentration.

    Returns None for "NA", blanks, text, infinity, and negative numbers
    (a concentration cannot be negative, so that is a sensor/data fault).
    """
    number = _to_float(value)
    if number is None or number < 0:
        return None
    return number


def first_number(row: dict, field_names: tuple[str, ...]) -> float | None:
    """Return the first usable number among `field_names` in a row.

    Names are tried in order (preferred name first). A name whose value is
    missing, "NA" or otherwise unusable is skipped, so an old alias can still
    supply a value. If none works, the result is None (never a guess).
    """
    for name in field_names:
        number = parse_number(row.get(name))
        if number is not None:
            return number
    return None


def first_text(row: dict, field_names: tuple[str, ...]) -> str | None:
    """Like `first_number`, but for text fields such as a unit."""
    for name in field_names:
        text = _clean_text(row.get(name))
        if text is not None:
            return text
    return None


def parse_coordinate(value, limit: float) -> float | None:
    """Parse a latitude (limit=90) or longitude (limit=180)."""
    number = _to_float(value)
    if number is None or abs(number) > limit:
        return None
    return number


def parse_last_update(value) -> datetime | None:
    """Parse the dataset's `last_update` text as an IST datetime."""
    text = _clean_text(value)
    if text is None:
        return None
    for fmt in _TIMESTAMP_FORMATS:
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=IST)
        except ValueError:
            continue
    return None


def normalise_pollutant_id(value) -> str | None:
    """Map a feed's pollutant_id (e.g. "PM2.5", "OZONE") to our key."""
    text = _clean_text(value)
    if text is None:
        return None
    simplified = re.sub(r"[^A-Z0-9]", "", text.upper())
    return _POLLUTANT_ALIASES.get(simplified)


# --------------------------------------------------------------------------
# Main entry point
# --------------------------------------------------------------------------

def _timestamp_rank(record: PollutantRecord) -> tuple[float, bool]:
    """Sort key used to choose between duplicate rows: newest, then has-a-value."""
    when = record.observed_at.timestamp() if record.observed_at else float("-inf")
    return (when, record.average is not None)


def parse_records(raw_records: Iterable[dict]) -> ParseResult:
    """Group raw rows by station and clean up their values."""
    stations: dict[tuple[str, str, str], Station] = {}
    rows_skipped = 0
    unrecognised: set[str] = set()

    for raw in raw_records:
        if not isinstance(raw, dict):
            rows_skipped += 1
            continue

        # Lower-case the keys so "Station" and "station" both work.
        row = {str(key).strip().lower(): value for key, value in raw.items()}

        name = _clean_text(row.get("station"))
        if name is None:
            rows_skipped += 1  # cannot identify the station
            continue

        city = _clean_text(row.get("city"))
        state = _clean_text(row.get("state"))
        if city:
            city = city.replace("_", " ")
        if state:
            state = state.replace("_", " ")  # e.g. "Uttar_Pradesh"

        identity = (
            (state or "").lower(),
            (city or "").lower(),
            name.lower(),
        )
        station = stations.get(identity)
        if station is None:
            station = Station(name=name, city=city, state=state, latitude=None, longitude=None)
            stations[identity] = station

        # Live rows carry latitude/longitude as text; bad or missing ones stay None.
        if not station.has_coordinates:
            lat = parse_coordinate(row.get("latitude", row.get("lat")), 90)
            lon = parse_coordinate(row.get("longitude", row.get("lon")), 180)
            if lat is not None and lon is not None:
                station.latitude, station.longitude = lat, lon

        # Which pollutant is this row about?
        raw_pollutant_id = _clean_text(row.get("pollutant_id"))
        if raw_pollutant_id is None:
            rows_skipped += 1
            continue
        key = normalise_pollutant_id(raw_pollutant_id)
        if key is None:
            unrecognised.add(raw_pollutant_id)
            continue

        record = PollutantRecord(
            key=key,
            label=POLLUTANT_LABELS[key],
            average=first_number(row, _AVG_FIELDS),
            minimum=first_number(row, _MIN_FIELDS),
            maximum=first_number(row, _MAX_FIELDS),
            unit=first_text(row, _UNIT_FIELDS),  # None when the feed has no unit
            observed_at=parse_last_update(row.get("last_update")),
        )

        # If the same pollutant appears twice, keep the newest row.
        existing = station.pollutants.get(key)
        if existing is None or _timestamp_rank(record) > _timestamp_rank(existing):
            station.pollutants[key] = record

    return ParseResult(
        stations=list(stations.values()),
        rows_skipped=rows_skipped,
        unrecognised_pollutant_ids=unrecognised,
    )
