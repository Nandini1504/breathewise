"""Focused tests for centralized comparison scoring."""

import pytest

from app.services.comparison_scoring import (
    MetricScore,
    accessibility_score,
    air_quality_score,
    data_confidence_score,
    overall_score,
    us_aqi_category,
)
from app.services.comparison_weights import (
    SPORT_WEIGHTS,
    SUPPORTED_SPORTS,
    WEIGHTS_VERSION,
)


def test_provisional_sport_weights_are_distinct_versioned_and_sum_to_100():
    assert WEIGHTS_VERSION.startswith("1.0")
    assert len(SPORT_WEIGHTS) == len(SUPPORTED_SPORTS)
    assert len({tuple(weights.as_dict().values()) for weights in SPORT_WEIGHTS.values()}) > 1
    for weights in SPORT_WEIGHTS.values():
        assert sum(weights.as_dict().values()) == 100


def test_us_aqi_categories_are_source_standard_aware():
    assert us_aqi_category(50) == "Good"
    assert us_aqi_category(100) == "Moderate"
    assert us_aqi_category(151) == "Unhealthy"
    assert us_aqi_category(301) == "Hazardous"


def test_us_aqi_100_is_not_a_medical_safety_eligibility_rule():
    metric = air_quality_score(100)

    assert metric.details["category"] == "Moderate"
    assert metric.value == 80
    assert "medical" not in metric.reason.lower()


def test_missing_metric_weights_are_not_renormalized():
    weights = SPORT_WEIGHTS["football"]
    metrics = {
        "air_quality": None,
        "data_confidence": None,
        "weather_suitability": None,
        "accessibility": None,
    }
    result = overall_score(metric_scores=metrics, weights=weights)

    assert result.status == "insufficient"
    assert result.value is None
    assert result.coverage == 0
    assert result.available_weight == 0


def test_available_metrics_use_original_weight_denominator():
    weights = SPORT_WEIGHTS["football"]
    metrics = {
        "air_quality": None,
        "data_confidence": None,
        "weather_suitability": None,
        "accessibility": type(
            "Metric",
            (),
            {"value": 100.0},
        )(),
    }
    result = overall_score(metric_scores=metrics, weights=weights)

    assert result.status == "insufficient"
    assert result.coverage == 0.30
    assert result.available_weight == 30


def test_overall_score_coverage_and_confidence_are_separate():
    weights = SPORT_WEIGHTS["football"]
    metrics = {
        "air_quality": type("Metric", (), {"value": 80.0})(),
        "data_confidence": type("Metric", (), {"value": 90.0})(),
        "weather_suitability": None,
        "accessibility": type("Metric", (), {"value": 80.0})(),
    }
    result = overall_score(metric_scores=metrics, weights=weights)

    assert result.status == "available"
    assert result.coverage == 0.80
    assert result.available_weight == 80
    assert result.confidence == "medium"
    assert result.value == 80 * 0.35 + 90 * 0.15 + 80 * 0.30


def test_full_factor_coverage_preserves_legacy_full_availability():
    weights = SPORT_WEIGHTS["football"]
    metrics = {
        "air_quality": MetricScore(
            value=80,
            reason="test",
            details={"factor_coverage": 1.0},
        ),
        "data_confidence": MetricScore(
            value=90,
            reason="test",
            details={"factor_coverage": 1.0},
        ),
        "weather_suitability": MetricScore(
            value=100,
            reason="test",
            details={"factor_coverage": 1.0},
        ),
        "accessibility": MetricScore(
            value=80,
            reason="test",
            details={"factor_coverage": 1.0},
        ),
    }

    result = overall_score(metric_scores=metrics, weights=weights)

    assert result.coverage == 1.0
    assert result.available_weight == 100
    assert result.partial_metrics == []
    assert result.missing_metrics == []


def test_partial_factor_coverage_reduces_available_weight_not_score():
    weights = SPORT_WEIGHTS["football"]
    metrics = {
        "air_quality": MetricScore(80, "test", {}),
        "data_confidence": MetricScore(90, "test", {}),
        "weather_suitability": MetricScore(
            50,
            "test",
            {"factor_coverage": 0.5},
        ),
        "accessibility": MetricScore(80, "test", {}),
    }

    result = overall_score(metric_scores=metrics, weights=weights)

    assert result.coverage == 0.90
    assert result.available_weight == 90
    assert result.partial_metrics == ["weather_suitability"]
    assert result.missing_metrics == []
    assert result.value == 80 * 0.35 + 90 * 0.15 + 50 * 0.20 + 80 * 0.30


def test_zero_factor_coverage_is_reported_as_missing():
    weights = SPORT_WEIGHTS["football"]
    metrics = {
        "air_quality": MetricScore(80, "test", {}),
        "data_confidence": MetricScore(90, "test", {}),
        "weather_suitability": MetricScore(
            0,
            "test",
            {"factor_coverage": 0.0},
        ),
        "accessibility": MetricScore(80, "test", {}),
    }

    result = overall_score(metric_scores=metrics, weights=weights)

    assert result.coverage == 0.80
    assert result.available_weight == 80
    assert result.partial_metrics == []
    assert result.missing_metrics == ["weather_suitability"]
    assert result.invalid_coverage_metrics == []


def test_missing_factor_coverage_metadata_retains_full_availability():
    weights = SPORT_WEIGHTS["football"]
    metrics = {
        "air_quality": MetricScore(80, "test", {}),
        "data_confidence": MetricScore(90, "test", {}),
        "weather_suitability": MetricScore(100, "test", {}),
        "accessibility": MetricScore(80, "test", {}),
    }

    result = overall_score(metric_scores=metrics, weights=weights)

    assert result.coverage == 1.0
    assert result.available_weight == 100
    assert result.partial_metrics == []
    assert result.missing_metrics == []


@pytest.mark.parametrize(
    "coverage",
    [None, "0.5", True, -0.1, 1.1, float("nan"), float("inf")],
)
def test_invalid_factor_coverage_is_unavailable_not_full(coverage):
    weights = SPORT_WEIGHTS["football"]
    metrics = {
        "air_quality": MetricScore(80, "test", {}),
        "data_confidence": MetricScore(90, "test", {}),
        "weather_suitability": MetricScore(
            100,
            "test",
            {"factor_coverage": coverage},
        ),
        "accessibility": MetricScore(80, "test", {}),
    }

    result = overall_score(metric_scores=metrics, weights=weights)

    assert result.coverage == 0.80
    assert result.available_weight == 80
    assert result.partial_metrics == []
    assert result.missing_metrics == ["weather_suitability"]
    assert result.invalid_coverage_metrics == ["weather_suitability"]


def test_data_confidence_and_accessibility_are_independent_metrics():
    confidence = data_confidence_score(
        freshness_minutes=20,
        stale_after_minutes=180,
        max_age_minutes=1440,
        distance_km=3,
        completeness=1,
        provenance="open_meteo",
    )
    access = accessibility_score(
        distance_km=2,
        access="public",
        fee="no",
    )

    assert confidence.value == 95
    assert access.value == 93
