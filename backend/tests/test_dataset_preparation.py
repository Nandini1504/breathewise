"""Offline tests for the ML-ready dataset preparation module."""

from datetime import datetime, timedelta, timezone

from app.schemas import (
    GroundDiscoveryResponse,
    GroundQuery,
    GroundResult,
    GroundSource,
    GroundTags,
)
from app.services.cpcb_parser import IST, PollutantRecord, Station
from app.services.dataset_preparation import (
    CpcbSnapshot,
    DatasetPreparationInput,
    OpenMeteoWeatherInput,
    prepare_dataset_rows,
)
from app.services.open_meteo_client import OpenMeteoResult


def ground(
    ground_id: str,
    *,
    latitude: float,
    longitude: float,
) -> GroundResult:
    return GroundResult(
        ground_id=ground_id,
        id=None,
        osm_type=None,
        osm_id=None,
        name=f"Ground {ground_id}",
        latitude=latitude,
        longitude=longitude,
        distance_km=0.0,
        facility_type="pitch",
        sports=["football"],
        original_sports=["soccer"],
        tags=GroundTags(name=f"Ground {ground_id}", sport="soccer"),
    )


def grounds(*ground_rows: GroundResult) -> GroundDiscoveryResponse:
    return GroundDiscoveryResponse(
        query=GroundQuery(
            latitude=23.0,
            longitude=77.0,
            radius_km=8.0,
        ),
        source=GroundSource(
            kind="curated",
            provider="Test ground provider",
            retrieved_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
            note="Synthetic ground data",
        ),
        grounds=list(ground_rows),
        count=len(ground_rows),
    )


def pollutant(
    *,
    average: float | None,
    observed_at: datetime | None,
    unit: str | None = None,
    minimum: float | None = None,
    maximum: float | None = None,
) -> PollutantRecord:
    return PollutantRecord(
        key="pm10",
        label="PM10",
        average=average,
        minimum=minimum,
        maximum=maximum,
        unit=unit,
        observed_at=observed_at,
    )


def station(
    name: str,
    *,
    latitude: float | None,
    longitude: float | None,
    pm10: PollutantRecord | None,
) -> Station:
    pollutants = {"pm10": pm10} if pm10 is not None else {}
    return Station(
        name=name,
        city="Test City",
        state="Test State",
        latitude=latitude,
        longitude=longitude,
        pollutants=pollutants,
    )


def air_result(
    *,
    valid_at: datetime,
    retrieved_at: datetime,
) -> OpenMeteoResult:
    return OpenMeteoResult(
        values={"pm10": 22.5, "pm2_5": None},
        units={"pm10": "μg/m³", "pm2_5": None},
        us_aqi=None,
        valid_at=valid_at,
        retrieved_at=retrieved_at,
        grid_latitude=23.1,
        grid_longitude=77.1,
        attribution="Synthetic Open-Meteo attribution",
    )


def input_data(
    *,
    ground_rows: tuple[GroundResult, ...],
    stations: list[Station],
    feature_timestamp: datetime,
    air_by_ground: dict[str, OpenMeteoResult] | None = None,
    weather_by_ground: dict[str, OpenMeteoWeatherInput] | None = None,
    stale_after_minutes: int = 180,
    max_age_minutes: int = 1440,
) -> DatasetPreparationInput:
    return DatasetPreparationInput(
        grounds=grounds(*ground_rows),
        cpcb_snapshot=CpcbSnapshot(
            stations=stations,
            retrieved_at=feature_timestamp - timedelta(minutes=30),
            resource_id="test-resource",
        ),
        feature_timestamp=feature_timestamp,
        prepared_at=feature_timestamp + timedelta(minutes=1),
        open_meteo_air_by_ground=air_by_ground or {},
        weather_by_ground=weather_by_ground,
        stale_after_minutes=stale_after_minutes,
        max_age_minutes=max_age_minutes,
    )


def test_one_row_per_ground_uses_nearest_valid_station():
    feature_timestamp = datetime(2026, 1, 1, 0, 30, tzinfo=timezone.utc)
    rows = prepare_dataset_rows(
        input_data(
            ground_rows=(
                ground("one", latitude=23.0, longitude=77.0),
                ground("two", latitude=24.0, longitude=78.0),
            ),
            stations=[
                station(
                    "Far",
                    latitude=24.0,
                    longitude=78.0,
                    pm10=pollutant(
                        average=99.0,
                        observed_at=feature_timestamp,
                    ),
                ),
                station(
                    "Nearest",
                    latitude=23.01,
                    longitude=77.01,
                    pm10=pollutant(
                        average=12.0,
                        observed_at=feature_timestamp,
                    ),
                ),
                station(
                    "Invalid",
                    latitude=float("nan"),
                    longitude=77.0,
                    pm10=pollutant(
                        average=50.0,
                        observed_at=feature_timestamp,
                    ),
                ),
            ],
            feature_timestamp=feature_timestamp,
        )
    )

    assert len(rows) == 2
    assert rows[0].ground_id == "one"
    assert rows[0].cpcb_station_name == "Nearest"
    assert rows[0].cpcb_station_to_ground_distance_km is not None
    assert rows[0].cpcb_station_to_ground_distance_km < 2.0
    assert rows[1].cpcb_station_name == "Far"
    assert rows[1].cpcb_station_to_ground_distance_km < 0.1


def test_cpcb_and_open_meteo_values_stay_separate():
    feature_timestamp = datetime(2026, 1, 1, 0, 30, tzinfo=timezone.utc)
    air = air_result(
        valid_at=feature_timestamp - timedelta(minutes=10),
        retrieved_at=feature_timestamp - timedelta(minutes=5),
    )
    row = prepare_dataset_rows(
        input_data(
            ground_rows=(ground("one", latitude=23.0, longitude=77.0),),
            stations=[
                station(
                    "CPCB",
                    latitude=23.0,
                    longitude=77.0,
                    pm10=pollutant(
                        average=40.0,
                        minimum=30.0,
                        maximum=50.0,
                        observed_at=feature_timestamp - timedelta(minutes=20),
                        unit=None,
                    ),
                )
            ],
            feature_timestamp=feature_timestamp,
            air_by_ground={"one": air},
        )
    )[0]

    assert row.cpcb_source_kind == "station_measurement"
    assert row.cpcb_pollutants["pm10"].average == 40.0
    assert row.cpcb_pollutants["pm10"].unit is None
    assert row.open_meteo_air_source_kind == "model_estimate"
    assert row.open_meteo_air_provider == "Open-Meteo Air Quality API"
    assert row.open_meteo_air_pollutants["pm10"].value == 22.5
    assert row.open_meteo_air_pollutants["pm10"].unit == "μg/m³"
    assert row.open_meteo_air_pollutants["pm2_5"].value is None
    assert row.open_meteo_air_pollutants["pm2_5"].unit is None
    assert row.open_meteo_air_valid_at == air.valid_at
    assert row.open_meteo_air_retrieved_at == air.retrieved_at
    assert row.open_meteo_air_valid_age_minutes == 10
    assert row.open_meteo_air_valid_freshness == "fresh"
    assert row.cpcb_resource_id == "test-resource"
    assert row.cpcb_source_provider == "CPCB real-time air quality feed via data.gov.in"


def test_missing_values_and_units_remain_none():
    feature_timestamp = datetime(2026, 1, 1, 0, 30, tzinfo=timezone.utc)
    row = prepare_dataset_rows(
        input_data(
            ground_rows=(ground("one", latitude=23.0, longitude=77.0),),
            stations=[
                station(
                    "CPCB",
                    latitude=23.0,
                    longitude=77.0,
                    pm10=pollutant(
                        average=None,
                        observed_at=None,
                        unit=None,
                    ),
                )
            ],
            feature_timestamp=feature_timestamp,
        )
    )[0]

    pm10 = row.cpcb_pollutants["pm10"]
    assert pm10.available is False
    assert pm10.average is None
    assert pm10.minimum is None
    assert pm10.maximum is None
    assert pm10.unit is None
    assert pm10.observed_at is None
    assert pm10.age_minutes is None
    assert pm10.freshness == "unknown"


def test_timestamp_features_include_utc_and_ist():
    feature_timestamp = datetime(2026, 1, 1, 0, 30, tzinfo=timezone.utc)
    row = prepare_dataset_rows(
        input_data(
            ground_rows=(ground("one", latitude=23.0, longitude=77.0),),
            stations=[],
            feature_timestamp=feature_timestamp,
        )
    )[0]

    assert row.feature_timestamp_utc == feature_timestamp
    assert row.feature_timestamp_ist == feature_timestamp.astimezone(IST)
    assert row.utc_hour == 0
    assert row.utc_minute == 30
    assert row.ist_hour == 6
    assert row.ist_minute == 0
    assert row.utc_day_of_week == 3
    assert row.ist_day_of_week == 3
    assert row.utc_is_weekend is False
    assert row.ist_is_weekend is False


def test_stale_observation_is_preserved_and_marked():
    feature_timestamp = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    row = prepare_dataset_rows(
        input_data(
            ground_rows=(ground("one", latitude=23.0, longitude=77.0),),
            stations=[
                station(
                    "CPCB",
                    latitude=23.0,
                    longitude=77.0,
                    pm10=pollutant(
                        average=41.0,
                        observed_at=feature_timestamp - timedelta(minutes=200),
                    ),
                )
            ],
            feature_timestamp=feature_timestamp,
        )
    )[0]

    pm10 = row.cpcb_pollutants["pm10"]
    assert pm10.available is True
    assert pm10.average == 41.0
    assert pm10.age_minutes == 200
    assert pm10.freshness == "stale"


def test_expired_and_future_observations_have_expected_freshness():
    feature_timestamp = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    rows = prepare_dataset_rows(
        input_data(
            ground_rows=(ground("expired", latitude=23.0, longitude=77.0),),
            stations=[
                station(
                    "CPCB",
                    latitude=23.0,
                    longitude=77.0,
                    pm10=pollutant(
                        average=41.0,
                        observed_at=feature_timestamp - timedelta(minutes=1500),
                    ),
                )
            ],
            feature_timestamp=feature_timestamp,
        )
    )
    assert rows[0].cpcb_pollutants["pm10"].freshness == "expired"

    rows = prepare_dataset_rows(
        input_data(
            ground_rows=(ground("future", latitude=23.0, longitude=77.0),),
            stations=[
                station(
                    "CPCB",
                    latitude=23.0,
                    longitude=77.0,
                    pm10=pollutant(
                        average=41.0,
                        observed_at=feature_timestamp + timedelta(minutes=11),
                    ),
                )
            ],
            feature_timestamp=feature_timestamp,
        )
    )
    assert rows[0].cpcb_pollutants["pm10"].age_minutes is None
    assert rows[0].cpcb_pollutants["pm10"].freshness == "unknown"


def test_weather_fields_are_only_populated_when_supplied():
    feature_timestamp = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    weather = OpenMeteoWeatherInput(
        values={
            "temperature_2m": 29.5,
            "relative_humidity_2m": 62.0,
            "wind_speed_10m": 8.2,
            "precipitation": 0.0,
        },
        units={
            "temperature_2m": "°C",
            "relative_humidity_2m": "%",
            "wind_speed_10m": "km/h",
            "precipitation": "mm",
        },
        valid_at=feature_timestamp,
        retrieved_at=feature_timestamp - timedelta(minutes=2),
        grid_latitude=23.1,
        grid_longitude=77.1,
    )
    row = prepare_dataset_rows(
        input_data(
            ground_rows=(ground("one", latitude=23.0, longitude=77.0),),
            stations=[],
            feature_timestamp=feature_timestamp,
            weather_by_ground={"one": weather},
        )
    )[0]

    assert row.weather_source_kind == "model_estimate"
    assert row.weather_temperature_2m == 29.5
    assert row.weather_temperature_2m_unit == "°C"
    assert row.weather_relative_humidity_2m == 62.0
    assert row.weather_wind_speed_10m == 8.2
    assert row.weather_precipitation == 0.0
    assert row.weather_precipitation_unit == "mm"

    absent = prepare_dataset_rows(
        input_data(
            ground_rows=(ground("one", latitude=23.0, longitude=77.0),),
            stations=[],
            feature_timestamp=feature_timestamp,
        )
    )[0]
    assert absent.weather_source_kind is None
    assert absent.weather_temperature_2m is None
    assert absent.weather_temperature_2m_unit is None
    assert absent.weather_valid_freshness == "unknown"


def test_missing_weather_values_and_units_remain_none():
    feature_timestamp = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    weather = OpenMeteoWeatherInput(
        values={"temperature_2m": 29.5},
        units={"temperature_2m": "°C"},
        valid_at=feature_timestamp,
        retrieved_at=feature_timestamp,
    )
    row = prepare_dataset_rows(
        input_data(
            ground_rows=(ground("one", latitude=23.0, longitude=77.0),),
            stations=[],
            feature_timestamp=feature_timestamp,
            weather_by_ground={"one": weather},
        )
    )[0]

    assert row.weather_temperature_2m == 29.5
    assert row.weather_relative_humidity_2m is None
    assert row.weather_relative_humidity_2m_unit is None
    assert row.weather_wind_speed_10m is None
    assert row.weather_precipitation is None


def test_no_station_keeps_all_cpcb_pollutants_missing():
    feature_timestamp = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    row = prepare_dataset_rows(
        input_data(
            ground_rows=(ground("one", latitude=23.0, longitude=77.0),),
            stations=[
                station(
                    "No coordinates",
                    latitude=None,
                    longitude=None,
                    pm10=pollutant(
                        average=41.0,
                        observed_at=feature_timestamp,
                    ),
                )
            ],
            feature_timestamp=feature_timestamp,
        )
    )[0]

    assert row.cpcb_station_name is None
    assert row.cpcb_station_to_ground_distance_km is None
    assert set(row.cpcb_pollutants) == {
        "pm2_5",
        "pm10",
        "carbon_monoxide",
        "nitrogen_dioxide",
        "sulphur_dioxide",
        "ozone",
    }
    assert all(
        pollutant_features.available is False
        for pollutant_features in row.cpcb_pollutants.values()
    )


def test_future_targets_remain_none():
    feature_timestamp = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    row = prepare_dataset_rows(
        input_data(
            ground_rows=(ground("one", latitude=23.0, longitude=77.0),),
            stations=[],
            feature_timestamp=feature_timestamp,
        )
    )[0]

    assert row.target_timestamp is None
    assert row.target_pm2_5 is None
    assert row.target_pm10 is None
    assert row.target_source is None
