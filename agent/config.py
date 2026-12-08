"""Configuration and domain constants for Van Planner (Cook County, IL)."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class ScoringWeights:
    """Data-team 40 / 35 / 25 three-pillar weights."""
    unmet_need: float = 0.40
    access_gap: float = 0.35
    mobility_barrier: float = 0.25


@dataclass(frozen=True)
class Settings:
    project_id: str = os.getenv("GOOGLE_CLOUD_PROJECT", "")
    location: str = os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1")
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
    equity_disparity_floor: float = 0.80  # Federal 4/5ths benchmark
    tie_score_delta: float = 0.02         # Fallback if _crude95ci not loaded
    min_spacing_floor_km: float = 2.5     # Scaled up by county median safety-net distance
    trend_z_threshold: float = 1.5        # Trailing 8-week mean + 1.5 SD
    max_plan_revisions: int = 3
    workflow_timeout_sec: float = 120.0
    limited_english_pivot_pct: float = 15.0
    no_internet_paper_pct: float = 15.0


SETTINGS = Settings()
WEIGHTS = ScoringWeights()
