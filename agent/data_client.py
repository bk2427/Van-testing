"""BigQuery / local-fixture data client for Van Planner.

Uses live BigQuery when USE_MOCK_DATA=0 and GOOGLE_CLOUD_PROJECT is set,
falling back cleanly to Cook County fixtures for offline testing before UI.
"""

from __future__ import annotations

from typing import Any

from .config import SETTINGS
from .fixtures import (
    MOCK_ACS_DEMOGRAPHICS,
    MOCK_BURDEN_TRACTS,
    MOCK_CARE_SITES_STATE,
    MOCK_EXPOSURE_TRACTS,
    MOCK_TRACT_ACCESS,
    build_mock_trends,
)


def _use_mock() -> bool:
    return SETTINGS.use_mock_data or not SETTINGS.project_id


def _run_bq(query: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    from google.cloud import bigquery

    client = bigquery.Client(project=SETTINGS.project_id)
    job_config = bigquery.QueryJobConfig()
    if params:
        bq_params = []
        for k, v in params.items():
            ptype = "INT64" if isinstance(v, int) else "STRING"
            bq_params.append(bigquery.ScalarQueryParameter(k, ptype, v))
        job_config.query_parameters = bq_params
    rows = client.query(query, job_config=job_config).result()
    return [dict(r) for r in rows]


def fetch_tract_burden(county_fips: str | None = None) -> list[dict[str, Any]]:
    fips = (county_fips or SETTINGS.county_fips).zfill(5)
    if _use_mock():
        return [dict(r) for r in MOCK_BURDEN_TRACTS]
    sql = f"""
      SELECT
        LPAD(CAST(b.geo_id AS STRING), 11, '0') AS geo_id,
        b.svi_total_pop,
        NULLIF(b.pct_uninsured, -999) AS pct_uninsured,
        NULLIF(b.pctile_uninsured, -999) AS pctile_uninsured,
        NULLIF(b.pct_checkup, -999) AS pct_checkup,
        NULLIF(b.pct_diabetes, -999) AS pct_diabetes,
        NULLIF(b.pct_high_bp, -999) AS pct_high_bp,
        NULLIF(b.pct_asthma, -999) AS pct_asthma,
        NULLIF(b.pct_copd, -999) AS pct_copd,
        NULLIF(b.pct_no_vehicle, -999) AS pct_no_vehicle,
        NULLIF(b.pctile_no_vehicle, -999) AS pctile_no_vehicle,
        NULLIF(b.pct_lack_transport, -999) AS pct_lack_transport,
        NULLIF(b.mobility_crudeprev_, -999) AS pct_mobility_difficulty,
        NULLIF(b.pct_age_65_plus, -999) AS pct_age_65_plus,
        NULLIF(b.pct_age_17_under, -999) AS pct_age_17_under,
        NULLIF(b.pct_limited_english, -999) AS pct_limited_english,
        NULLIF(b.pct_no_internet, -999) AS pct_no_internet,
        b.centroid_lat,
        b.centroid_lon
      FROM `{SETTINGS.project_id}.{SETTINGS.bq_dataset}.burden_tracts` b
      WHERE STARTS_WITH(LPAD(CAST(b.geo_id AS STRING), 11, '0'), @county_fips)
    """
    return _run_bq(sql, {"county_fips": fips})


def fetch_exposure_tracts(county_fips: str | None = None) -> list[dict[str, Any]]:
    """LEFT JOIN from burden_tracts so unmodeled small tracts aren't dropped."""
    fips = (county_fips or SETTINGS.county_fips).zfill(5)
    if _use_mock():
        return [dict(r) for r in MOCK_EXPOSURE_TRACTS]
    sql = f"""
      SELECT
        LPAD(CAST(b.geo_id AS STRING), 11, '0') AS geo_id,
        e.pm25_mean,
        e.pm25_max,
        e.days_over_12,
        e.days_over_20,
        e.days_over_25,
        e.days_over_35
      FROM `{SETTINGS.project_id}.{SETTINGS.bq_dataset}.burden_tracts` b
      LEFT JOIN `{SETTINGS.project_id}.{SETTINGS.bq_dataset}.exposure_tracts` e
        ON LPAD(CAST(b.geo_id AS STRING), 11, '0') = LPAD(CAST(e.geo_id AS STRING), 11, '0')
      WHERE STARTS_WITH(LPAD(CAST(b.geo_id AS STRING), 11, '0'), @county_fips)
    """
    return _run_bq(sql, {"county_fips": fips})


def fetch_tract_access(county_fips: str | None = None) -> list[dict[str, Any]]:
    fips = (county_fips or SETTINGS.county_fips).zfill(5)
    if _use_mock():
        return [dict(r) for r in MOCK_TRACT_ACCESS]
    sql = f"""
      SELECT
        LPAD(CAST(a.geo_id AS STRING), 11, '0') AS geo_id,
        a.km_to_any_care,
        a.km_to_safety_net,
        a.extra_km_if_uninsured,
        COALESCE(MAX(s.HPSA_SCORE), 0) AS hpsa_score
      FROM `{SETTINGS.project_id}.{SETTINGS.bq_dataset}.tract_access` a
      LEFT JOIN `{SETTINGS.project_id}.{SETTINGS.bq_dataset}.shortage_areas` s
        ON STARTS_WITH(LPAD(CAST(a.geo_id AS STRING), 11, '0'), @county_fips)
        AND s.HPSA_STATUS_DESC != 'Proposed For Withdrawal'
      WHERE STARTS_WITH(LPAD(CAST(a.geo_id AS STRING), 11, '0'), @county_fips)
      GROUP BY 1, 2, 3, 4
    """
    return _run_bq(sql, {"county_fips": fips})


def fetch_exposure_tracts(county_fips: str | None = None) -> list[dict[str, Any]]:
    """LEFT JOIN from burden_tracts so unmodeled small tracts aren't dropped."""
    fips = (county_fips or SETTINGS.county_fips).zfill(5)
    if _use_mock():
        return [dict(r) for r in MOCK_EXPOSURE_TRACTS]
    sql = f"""
      SELECT
        LPAD(CAST(b.geo_id AS STRING), 11, '0') AS geo_id,
        e.pm25_mean,
        e.pm25_max,
        e.days_over_12,
        e.days_over_20,
        e.days_over_25,
        e.days_over_35
      FROM `{SETTINGS.project_id}.{SETTINGS.bq_dataset}.burden_tracts` b
      LEFT JOIN `{SETTINGS.project_id}.{SETTINGS.bq_dataset}.exposure_tracts` e
        ON LPAD(CAST(b.geo_id AS STRING), 11, '0') = LPAD(CAST(e.geo_id AS STRING), 11, '0')
      WHERE STARTS_WITH(LPAD(CAST(b.geo_id AS STRING), 11, '0'), @county_fips)
    """
    return _run_bq(sql, {"county_fips": fips})


def fetch_care_sites_state() -> list[dict[str, Any]]:
    if _use_mock():
        return [dict(r) for r in MOCK_CARE_SITES_STATE]
    sql = f"""
      SELECT
        site_name,
        site_kind,
        address,
        lat,
        lon,
        TOT_OPER_HR_PER_WEEK,
        SITE_POP_TYP_DESC
      FROM `{SETTINGS.project_id}.{SETTINGS.bq_dataset}.care_sites_state`
      WHERE lat IS NOT NULL AND lon IS NOT NULL
    """
    return _run_bq(sql)


def fetch_disease_weekly(county_fips: str | None = None) -> list[dict[str, Any]]:
    fips_int = int((county_fips or SETTINGS.county_fips).lstrip("0") or "0")
    if _use_mock():
        return build_mock_trends()
    sql = f"""
      SELECT
        CAST(week_end AS STRING) AS week_end,
        percent_visits_covid,
        percent_visits_influenza,
        percent_visits_rsv
      FROM `{SETTINGS.project_id}.{SETTINGS.bq_dataset}.disease_weekly`
      WHERE fips = @county_fips_int
      ORDER BY week_end DESC
      LIMIT 201
    """
    return _run_bq(sql, {"county_fips_int": fips_int})


def fetch_acs_demographics(county_fips: str | None = None) -> list[dict[str, Any]]:
    """AUDITOR ONLY: never call this from Planner tools."""
    fips = (county_fips or SETTINGS.county_fips).zfill(5)
    if _use_mock():
        return [dict(r) for r in MOCK_ACS_DEMOGRAPHICS]
    sql = f"""
      SELECT
        LPAD(CAST(geo_id AS STRING), 11, '0') AS geo_id,
        total_pop,
        white_pop,
        black_pop,
        hispanic_pop,
        asian_pop
      FROM `{SETTINGS.acs_table}`
      WHERE STARTS_WITH(LPAD(CAST(geo_id AS STRING), 11, '0'), @county_fips)
    """
    return _run_bq(sql, {"county_fips": fips})


def fetch_exposure_tracts(county_fips: str | None = None) -> list[dict[str, Any]]:
    """LEFT JOIN from burden_tracts so unmodeled small tracts aren't dropped."""
    fips = (county_fips or SETTINGS.county_fips).zfill(5)
    if _use_mock():
        return [dict(r) for r in MOCK_EXPOSURE_TRACTS]
    sql = f"""
      SELECT
        LPAD(CAST(b.geo_id AS STRING), 11, '0') AS geo_id,
        e.pm25_mean,
        e.pm25_max,
        e.days_over_12,
        e.days_over_20,
        e.days_over_25,
        e.days_over_35
      FROM `{SETTINGS.project_id}.{SETTINGS.bq_dataset}.burden_tracts` b
      LEFT JOIN `{SETTINGS.project_id}.{SETTINGS.bq_dataset}.exposure_tracts` e
        ON LPAD(CAST(b.geo_id AS STRING), 11, '0') = LPAD(CAST(e.geo_id AS STRING), 11, '0')
      WHERE STARTS_WITH(LPAD(CAST(b.geo_id AS STRING), 11, '0'), @county_fips)
    """
    return _run_bq(sql, {"county_fips": fips})
