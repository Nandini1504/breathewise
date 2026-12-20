"""Small, typed scoring helpers for the ground comparison MVP."""

import math
from dataclasses import dataclass, field
from typing import Literal

from .comparison_weights import ComparisonWeights


@dataclass(frozen=True)
class MetricScore:
    value: float
    reason: str
    details: dict[str, object]


@dataclass(frozen=True)
class OverallScore:
    status: Literal["available", "insufficient"]
    value: float | None
    coverage: float
    confidence: Literal["high", "medium", "low", "none"]
    available_weight: float
    missing_metrics: list[str]
    partial_metrics: list[str] = field(default_factory=list)
    invalid_coverage_metrics: list[str] = field(default_factory=list)


def _factor_coverage(metric: MetricScore) -> tuple[float | None, bool]:
    """Return coverage and whether coverage metadata was malformed."""
    details = getattr(metric, "details", None)
    if not isinstance(details, dict) or "factor_coverage" not in details:
        return 1.0, False

    coverage = details["factor_coverage"]
    if (
        isinstance(coverage, bool)
        or not isinstance(coverage, (int, float))
        or not math.isfinite(float(coverage))
        or not 0.0 <= float(coverage) <= 1.0
    ):
        return None, True
    return float(coverage), False


def us_aqi_category(value: int) -> str:
    if value <= 50:
        return "Good"
    if value <= 100:
        return "Moderate"
    if value <= 150:
        return "Unhealthy for Sensitive Groups"
    if value <= 200:
        return "Unhealthy"
    if value <= 300:
        return "Very Unhealthy"
    return "Hazardous"


def air_quality_score(value: int) -> MetricScore:
    category = us_aqi_category(value)
    scores = {
        "Good": 100.0,
        "Moderate": 80.0,
        "Unhealthy for Sensitive Groups": 55.0,
        "Unhealthy": 35.0,
        "Very Unhealthy": 15.0,
        "Hazardous": 0.0,
    }
    return MetricScore(
        value=scores[category],
        reason=f"Open-Meteo US AQI category: {category}.",
        details={"standard": "US AQI", "category": category, "value": value},
    )


def data_confidence_score(
    *,
    freshness_minutes: int | None,
    stale_after_minutes: int,
    max_age_minutes: int,
    distance_km: float | None,
    completeness: float,
    provenance: Literal["cpcb", "open_meteo"],
) -> MetricScore:
    freshness = 0.0
    if freshness_minutes is not None:
        if freshness_minutes <= stale_after_minutes:
            freshness = 35.0
        elif freshness_minutes <= max_age_minutes:
            freshness = 20.0

    distance = 0.0
    if distance_km is not None:
        if distance_km <= 5:
            distance = 25.0
        elif distance_km <= 25:
            distance = 20.0
        elif distance_km <= 50:
            distance = 12.0
        elif distance_km <= 100:
            distance = 5.0

    completeness_points = max(0.0, min(1.0, completeness)) * 20.0
    provenance_points = 20.0 if provenance == "cpcb" else 15.0
    value = freshness + distance + completeness_points + provenance_points
    return MetricScore(
        value=value,
        reason="Confidence reflects freshness, distance, completeness and provenance.",
        details={
            "freshness_minutes": freshness_minutes,
            "distance_km": distance_km,
            "completeness": completeness,
            "provenance": provenance,
            "freshness_points": freshness,
            "distance_points": distance,
            "completeness_points": completeness_points,
            "provenance_points": provenance_points,
        },
    )


def accessibility_score(
    *,
    distance_km: float,
    access: str | None,
    fee: str | None,
) -> MetricScore:
    if distance_km <= 1:
        distance_points = 70.0
    elif distance_km <= 5:
        distance_points = 63.0
    elif distance_km <= 10:
        distance_points = 52.5
    elif distance_km <= 25:
        distance_points = 35.0
    else:
        distance_points = 14.0

    access_value = (access or "").strip().lower()
    fee_value = (fee or "").strip().lower()
    if access_value in {"public", "yes", "permissive"}:
        access_points = 30.0
    elif access_value in {"private", "no"}:
        access_points = 0.0
    elif access_value:
        access_points = 10.0
    else:
        access_points = 20.0
    if fee_value == "yes":
        access_points = min(access_points, 15.0)

    value = distance_points + access_points
    return MetricScore(
        value=value,
        reason="Accessibility combines ground-to-user distance and available access evidence.",
        details={
            "distance_km": distance_km,
            "access": access,
            "fee": fee,
            "distance_points": distance_points,
            "access_points": access_points,
        },
    )


def overall_score(
    *,
    metric_scores: dict[str, MetricScore | None],
    weights: ComparisonWeights,
) -> OverallScore:
    weight_map = weights.as_dict()
    available_weight = 0.0
    weighted_points = 0.0
    missing: list[str] = []
    partial: list[str] = []
    invalid_coverage: list[str] = []

    for metric_name, weight in weight_map.items():
        metric = metric_scores.get(metric_name)
        if metric is None:
            missing.append(metric_name)
            continue

        coverage, malformed = _factor_coverage(metric)
        if malformed:
            invalid_coverage.append(metric_name)
            missing.append(metric_name)
            continue
        if coverage == 0.0:
            missing.append(metric_name)
            continue
        if coverage < 1.0:
            partial.append(metric_name)

        available_weight += weight * coverage
        weighted_points += metric.value * weight / 100.0

    critical_missing = "air_quality" in missing
    if critical_missing:
        return OverallScore(
            status="insufficient",
            value=None,
            coverage=available_weight / 100.0,
            confidence="none",
            available_weight=available_weight,
            missing_metrics=missing,
            partial_metrics=partial,
            invalid_coverage_metrics=invalid_coverage,
        )

    value = weighted_points
    coverage = available_weight / 100.0
    confidence_metric = metric_scores.get("data_confidence")
    confidence_value = confidence_metric.value if confidence_metric else 0.0
    if coverage >= 1.0 and confidence_value >= 80:
        confidence: Literal["high", "medium", "low", "none"] = "high"
    elif coverage >= 0.75 and confidence_value >= 60:
        confidence = "medium"
    else:
        confidence = "low"

    return OverallScore(
        status="available",
        value=value,
        coverage=coverage,
        confidence=confidence,
        available_weight=available_weight,
        missing_metrics=missing,
        partial_metrics=partial,
        invalid_coverage_metrics=invalid_coverage,
    )
