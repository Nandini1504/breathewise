from datetime import timedelta

import pytest

from app.services.cpcb_parser import (
    IST,
    normalise_pollutant_id,
    parse_coordinate,
    parse_last_update,
    parse_number,
    parse_records,
)

from .helpers import LIVE_SAMPLE_RECORD, row


@pytest.mark.parametrize(
    "value, expected",
    [
        ("93", 93.0),
        (93, 93.0),
        ("12.5", 12.5),
        ("1,234", 1234.0),
        ("NA", None),
        ("na", None),
        ("", None),
        (None, None),
        ("abc", None),
        ("-5", None),  # negative concentration = fault
        ("inf", None),
        ("nan", None),
        (True, None),
    ],
)
def test_parse_number(value, expected):
    assert parse_number(value) == expected


def test_parse_coordinate_range_and_missing():
    assert parse_coordinate("26.46", 90) == 26.46
    assert parse_coordinate("-12.5", 90) == -12.5  # negatives are fine here
    assert parse_coordinate("123", 90) is None  # out of range
    assert parse_coordinate("NA", 90) is None


def test_parse_last_update_is_ist():
    parsed = parse_last_update("11-07-2022 05:00:00")
    assert parsed is not None
    assert parsed.utcoffset() == timedelta(hours=5, minutes=30)
    assert (parsed.year, parsed.month, parsed.day, parsed.hour) == (2022, 7, 11, 5)
    assert parsed.tzinfo == IST


@pytest.mark.parametrize("value", [None, "", "NA", "not a date", "32-13-2022 99:99:99"])
def test_parse_last_update_invalid(value):
    assert parse_last_update(value) is None


@pytest.mark.parametrize(
    "raw, key",
    [
        ("PM2.5", "pm2_5"),
        ("pm2.5", "pm2_5"),
        ("PM10", "pm10"),
        ("NO2", "nitrogen_dioxide"),
        ("SO2", "sulphur_dioxide"),
        ("CO", "carbon_monoxide"),
        ("OZONE", "ozone"),
        ("O3", "ozone"),
        ("NH3", "ammonia"),
        ("PB", None),
        (None, None),
    ],
)
def test_pollutant_aliases(raw, key):
    assert normalise_pollutant_id(raw) == key


def test_parse_records_groups_by_station_and_cleans_values():
    result = parse_records(
        [
            row("Test Station A", "PM10", "93"),
            row("Test Station A", "PM2.5", "NA"),
            row("Test Station B", "PM10", "40", lat=None, lon=None),
        ]
    )
    assert len(result.stations) == 2
    station_a = next(s for s in result.stations if s.name == "Test Station A")
    assert station_a.has_coordinates
    assert station_a.state == "Test State"  # underscore replaced
    assert station_a.pollutants["pm10"].average == 93.0
    assert station_a.pollutants["pm2_5"].average is None  # "NA" stays missing
    assert station_a.pollutants["pm10"].unit is None  # feed gave no unit -> None
    station_b = next(s for s in result.stations if s.name == "Test Station B")
    assert not station_b.has_coordinates


def test_parse_records_skips_unusable_rows_and_reports_unknown_pollutants():
    bad_row = row()
    bad_row.pop("station")
    result = parse_records([bad_row, "not a dict", row(pollutant="PB")])
    assert result.rows_skipped == 2
    assert result.unrecognised_pollutant_ids == {"PB"}


def test_duplicate_rows_keep_the_newest():
    result = parse_records(
        [
            row(pollutant="PM10", avg="10", minutes_ago=120),
            row(pollutant="PM10", avg="99", minutes_ago=10),
        ]
    )
    assert result.stations[0].pollutants["pm10"].average == 99.0


def test_quality_flags():
    result = parse_records([row(avg="500", mn="100", mx="50")])
    flags = result.stations[0].pollutants["pm10"].quality_flags()
    assert "min_greater_than_max" in flags
    assert "average_outside_min_max" in flags


# --------------------------------------------------------------------------
# Live field names (avg_value / min_value / max_value) vs older aliases
# --------------------------------------------------------------------------

def test_live_field_names_are_parsed():
    record = row(avg="93", mn="57", mx="136")  # default = live names
    assert "avg_value" in record and "pollutant_avg" not in record

    pollutant = parse_records([record]).stations[0].pollutants["pm10"]
    assert (pollutant.average, pollutant.minimum, pollutant.maximum) == (93.0, 57.0, 136.0)


def test_legacy_field_names_are_still_parsed():
    record = row(avg="93", mn="57", mx="136", legacy_fields=True)
    assert "pollutant_avg" in record and "avg_value" not in record

    pollutant = parse_records([record]).stations[0].pollutants["pm10"]
    assert (pollutant.average, pollutant.minimum, pollutant.maximum) == (93.0, 57.0, 136.0)


def test_both_formats_give_identical_results():
    live = parse_records([row(avg="40", mn="10", mx="70")]).stations[0].pollutants["pm10"]
    old = parse_records([row(avg="40", mn="10", mx="70", legacy_fields=True)]).stations[0].pollutants["pm10"]
    assert (live.average, live.minimum, live.maximum) == (old.average, old.minimum, old.maximum)


def test_live_names_win_when_both_formats_are_present():
    record = row(avg="93")
    record["pollutant_avg"] = "5"  # old alias with a different value
    pollutant = parse_records([record]).stations[0].pollutants["pm10"]
    assert pollutant.average == 93.0


def test_alias_is_used_when_the_live_field_is_unusable():
    record = row(avg="NA")
    record["pollutant_avg"] = "7"
    assert parse_records([record]).stations[0].pollutants["pm10"].average == 7.0


def test_na_in_live_fields_stays_missing_not_zero():
    pollutant = parse_records([row(avg="NA", mn="NA", mx="")]).stations[0].pollutants["pm10"]
    assert pollutant.average is None
    assert pollutant.minimum is None
    assert pollutant.maximum is None


def test_no_unit_field_means_no_unit():
    """Live rows carry no unit; the parser must not make one up."""
    pollutant = parse_records([row()]).stations[0].pollutants["pm10"]
    assert pollutant.unit is None


def test_unit_is_kept_only_when_a_row_provides_one():
    pollutant = parse_records([row(unit="ug/m3")]).stations[0].pollutants["pm10"]
    assert pollutant.unit == "ug/m3"


def test_representative_real_response_record():
    """Structure of a real data.gov.in record (all values are text)."""
    result = parse_records([dict(LIVE_SAMPLE_RECORD)])

    assert result.rows_skipped == 0
    assert result.unrecognised_pollutant_ids == set()
    assert len(result.stations) == 1

    station = result.stations[0]
    assert station.name == "Kareemganj, Gaya - BSPCB"
    assert station.city == "Gaya"
    assert station.state == "Bihar"
    assert station.has_coordinates
    assert (station.latitude, station.longitude) == (24.792403, 84.992416)

    ozone = station.pollutants["ozone"]  # "OZONE" -> our "ozone" key
    assert (ozone.average, ozone.minimum, ozone.maximum) == (20.0, 18.0, 22.0)
    assert ozone.unit is None
    assert ozone.quality_flags() == []
    assert ozone.observed_at is not None
    assert (ozone.observed_at.year, ozone.observed_at.month, ozone.observed_at.day) == (2026, 12, 19)
    assert (ozone.observed_at.hour, ozone.observed_at.minute) == (1, 0)
    assert ozone.observed_at.utcoffset() == timedelta(hours=5, minutes=30)
