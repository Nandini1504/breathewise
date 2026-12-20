"""Centralized provisional weights for ground comparison."""

from dataclasses import dataclass
from typing import Literal


Sport = Literal[
    "football",
    "cricket",
    "tennis",
    "basketball",
    "running",
    "swimming",
]

SUPPORTED_SPORTS: tuple[Sport, ...] = (
    "football",
    "cricket",
    "tennis",
    "basketball",
    "running",
    "swimming",
)

WEIGHTS_VERSION = "1.0-unvalidated-hackathon-heuristics"
WEATHER_HEURISTICS_VERSION = "1.0-unvalidated-hackathon-heuristics"


@dataclass(frozen=True)
class ComparisonWeights:
    air_quality: int
    data_confidence: int
    weather_suitability: int
    accessibility: int

    def as_dict(self) -> dict[str, int]:
        return {
            "air_quality": self.air_quality,
            "data_confidence": self.data_confidence,
            "weather_suitability": self.weather_suitability,
            "accessibility": self.accessibility,
        }


@dataclass(frozen=True)
class WeatherFactorHeuristics:
    """One factor's provisional hackathon preference and acceptable bounds."""

    weight: int
    preferred_min: float
    preferred_max: float
    acceptable_min: float
    acceptable_max: float


@dataclass(frozen=True)
class SportWeatherHeuristics:
    temperature: WeatherFactorHeuristics
    relative_humidity: WeatherFactorHeuristics
    wind_speed: WeatherFactorHeuristics
    precipitation: WeatherFactorHeuristics

    def as_dict(self) -> dict[str, WeatherFactorHeuristics]:
        return {
            "temperature": self.temperature,
            "relative_humidity": self.relative_humidity,
            "wind_speed": self.wind_speed,
            "precipitation": self.precipitation,
        }


SPORT_WEIGHTS: dict[Sport, ComparisonWeights] = {
    "football": ComparisonWeights(35, 15, 20, 30),
    "cricket": ComparisonWeights(30, 15, 30, 25),
    "tennis": ComparisonWeights(30, 20, 30, 20),
    "basketball": ComparisonWeights(35, 15, 25, 25),
    "running": ComparisonWeights(40, 15, 25, 20),
    "swimming": ComparisonWeights(25, 15, 45, 15),
}


SPORT_WEATHER_HEURISTICS: dict[Sport, SportWeatherHeuristics] = {
    "football": SportWeatherHeuristics(
        temperature=WeatherFactorHeuristics(30, 15, 28, 5, 38),
        relative_humidity=WeatherFactorHeuristics(20, 30, 70, 10, 95),
        wind_speed=WeatherFactorHeuristics(25, 0, 20, 0, 40),
        precipitation=WeatherFactorHeuristics(25, 0, 0.5, 0, 5),
    ),
    "cricket": SportWeatherHeuristics(
        temperature=WeatherFactorHeuristics(25, 15, 32, 5, 40),
        relative_humidity=WeatherFactorHeuristics(15, 30, 75, 10, 95),
        wind_speed=WeatherFactorHeuristics(20, 0, 25, 0, 45),
        precipitation=WeatherFactorHeuristics(40, 0, 0.2, 0, 3),
    ),
    "tennis": SportWeatherHeuristics(
        temperature=WeatherFactorHeuristics(25, 15, 30, 5, 40),
        relative_humidity=WeatherFactorHeuristics(20, 30, 70, 10, 95),
        wind_speed=WeatherFactorHeuristics(35, 0, 15, 0, 35),
        precipitation=WeatherFactorHeuristics(20, 0, 0.2, 0, 3),
    ),
    "basketball": SportWeatherHeuristics(
        temperature=WeatherFactorHeuristics(25, 15, 32, 5, 40),
        relative_humidity=WeatherFactorHeuristics(20, 30, 75, 10, 95),
        wind_speed=WeatherFactorHeuristics(15, 0, 25, 0, 45),
        precipitation=WeatherFactorHeuristics(40, 0, 0.2, 0, 3),
    ),
    "running": SportWeatherHeuristics(
        temperature=WeatherFactorHeuristics(35, 10, 24, 0, 35),
        relative_humidity=WeatherFactorHeuristics(25, 30, 70, 10, 95),
        wind_speed=WeatherFactorHeuristics(25, 0, 20, 0, 40),
        precipitation=WeatherFactorHeuristics(15, 0, 1, 0, 5),
    ),
    "swimming": SportWeatherHeuristics(
        temperature=WeatherFactorHeuristics(35, 20, 32, 10, 40),
        relative_humidity=WeatherFactorHeuristics(20, 40, 80, 20, 100),
        wind_speed=WeatherFactorHeuristics(20, 0, 20, 0, 40),
        precipitation=WeatherFactorHeuristics(25, 0, 2, 0, 8),
    ),
}


def get_sport_weights(sport: str) -> ComparisonWeights:
    """Return a supported sport's provisional heuristic weights."""
    if sport not in SUPPORTED_SPORTS:
        raise ValueError(f"Unsupported sport: {sport}")
    return SPORT_WEIGHTS[sport]  # type: ignore[index]


def get_sport_weather_heuristics(sport: str) -> SportWeatherHeuristics:
    """Return a supported sport's provisional weather heuristics."""
    if sport not in SUPPORTED_SPORTS:
        raise ValueError(f"Unsupported sport: {sport}")
    return SPORT_WEATHER_HEURISTICS[sport]  # type: ignore[index]
