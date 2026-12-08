"""Configuration and domain constants for Van Planner (Cook County, IL)."""

from __future__ import annotations

import os
from dataclasses import dataclass

# Gemini 3.x models on Vertex AI are served from the "global" location, not a region such as
# us-central1 (a regional endpoint returns 404 NOT_FOUND for them). The Gen AI SDK reads
# GOOGLE_CLOUD_LOCATION, and nothing else in this app uses it (BigQuery has its own location),
# so point it at the model's location. Override with ADK_MODEL_LOCATION if your model is regional.
MODEL_LOCATION = os.getenv("ADK_MODEL_LOCATION", "global")
if MODEL_LOCATION:
    os.environ["GOOGLE_CLOUD_LOCATION"] = MODEL_LOCATION


@dataclass(frozen=True)
class ScoringWeights:
    """Data-team 40 / 35 / 25 three-pillar weights."""
    unmet_need: float = 0.40
    access_gap: float = 0.35
    mobility_barrier: float = 0.25


@dataclass(frozen=True)
class Settings:
    project_id: str = os.getenv("GOOGLE_CLOUD_PROJECT", "")
    location: str = os.getenv("GOOGLE_CLOUD_LOCATION", "global")
    bq_dataset: str = os.getenv("BQ_DATASET", "a4i_health")
    county_fips: str = os.getenv("COUNTY_FIPS", "17031").zfill(5)
    acs_table: str = os.getenv(
        "ACS_TABLE",
        "bigquery-public-data.census_bureau_acs.censustract_2020_5yr",
    )
    model_name: str = os.getenv("ADK_MODEL", "gemini-3.6-flash")
    toolbox_url: str = os.getenv("TOOLBOX_URL", "")
    use_mock_data: bool = os.getenv("USE_MOCK_DATA", "0") == "1"

    # Ethical & statistical thresholds
    # Audit tolerance: a group's share near the stops may differ from its share of the county's
    # highest-need neighborhoods by up to this many percentage points before the check flags it.
    audit_tolerance_pts: float = 10.0
    audit_need_baseline_share: float = 0.10  # top 10% of neighborhoods by need score
    tie_score_delta: float = 0.02         # Fallback if _crude95ci not loaded
    min_spacing_floor_km: float = 2.5     # Scaled up by county median safety-net distance
    trend_z_threshold: float = 1.5        # Trailing 8-week mean + 1.5 SD
    max_plan_revisions: int = 3
    workflow_timeout_sec: float = 120.0
    limited_english_pivot_pct: float = 15.0
    no_internet_paper_pct: float = 15.0


SETTINGS = Settings()
WEIGHTS = ScoringWeights()
