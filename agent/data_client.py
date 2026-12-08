"""BigQuery / local-fixture data client for Van Planner.

Uses live BigQuery when USE_MOCK_DATA=0 and GOOGLE_CLOUD_PROJECT is set,
falling back cleanly to Cook County fixtures for offline testing before UI.

The tables in `<project>.a4i_health` can come from two loaders that do not name
every column the same way: `notebooks/c5_01_load_explore.ipynb` (live pull) and
`scripts/load.sh` (Cloud Storage snapshot). Each query here reads the table's real
columns from INFORMATION_SCHEMA and picks the first name that exists, so the agent
works with either loader. A column that exists under no known name comes back as
NULL instead of failing the whole workflow.
"""

from __future__ import annotations

from functools import lru_cache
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


def _table(name: str) -> str:
    return f"`{SETTINGS.project_id}.{SETTINGS.bq_dataset}.{name}`"


@lru_cache(maxsize=None)
def _columns(table: str) -> dict[str, str]:
    """Map lower-cased column name -> (real name, data type) for a dataset table."""
    rows = _run_bq(
        f"""
        SELECT column_name, data_type
        FROM `{SETTINGS.project_id}.{SETTINGS.bq_dataset}.INFORMATION_SCHEMA.COLUMNS`
        WHERE table_name = @table_name
        """,
        {"table_name": table},
    )
    if not rows:
        raise RuntimeError(
            f"Table {SETTINGS.project_id}.{SETTINGS.bq_dataset}.{table} not found or has no columns. "
            f"Load the data first: bash scripts/load.sh {SETTINGS.county_fips}"
        )
    return {r["column_name"].lower(): (r["column_name"], r["data_type"]) for r in rows}


def _find(table: str, *candidates: str) -> tuple[str, str] | None:
    cols = _columns(table)
    for c in candidates:
        if c.lower() in cols:
            return cols[c.lower()]
    return None


def _num(table: str, alias: str, out: str, *candidates: str, sentinel: bool = True) -> str:
    """Numeric column as FLOAT64 under `out`, NULLing SVI's -999 sentinel; NULL if absent."""
    hit = _find(table, *candidates)
    if not hit:
        return f"CAST(NULL AS FLOAT64) AS {out}"
    expr = f"SAFE_CAST({alias}.`{hit[0]}` AS FLOAT64)"
    if sentinel:
        expr = f"NULLIF({expr}, -999)"
    return f"{expr} AS {out}"


def _str(table: str, alias: str, out: str, *candidates: str) -> str:
    hit = _find(table, *candidates)
    if not hit:
        return f"CAST(NULL AS STRING) AS {out}"
    return f"CAST({alias}.`{hit[0]}` AS STRING) AS {out}"


def _geo(alias: str) -> str:
    """11-character tract key, whatever type the loader stored it as."""
    return f"LPAD(CAST({alias}.geo_id AS STRING), 11, '0')"


def fetch_tract_burden(county_fips: str | None = None) -> list[dict[str, Any]]:
    fips = (county_fips or SETTINGS.county_fips).zfill(5)
    if _use_mock():
        return [dict(r) for r in MOCK_BURDEN_TRACTS]
    t = "burden_tracts"
    sql = f"""
      SELECT
        {_geo('b')} AS geo_id,
        {_num(t, 'b', 'svi_total_pop', 'svi_total_pop', 'total_pop')},
        {_num(t, 'b', 'pct_uninsured', 'pct_uninsured')},
        {_num(t, 'b', 'pctile_uninsured', 'pctile_uninsured')},
        {_num(t, 'b', 'pct_checkup', 'pct_checkup')},
        {_num(t, 'b', 'pct_diabetes', 'pct_diabetes')},
        {_num(t, 'b', 'pct_high_bp', 'pct_high_bp')},
        {_num(t, 'b', 'pct_asthma', 'pct_asthma')},
        {_num(t, 'b', 'pct_copd', 'pct_copd')},
        {_num(t, 'b', 'pct_no_vehicle', 'pct_no_vehicle')},
        {_num(t, 'b', 'pctile_no_vehicle', 'pctile_no_vehicle')},
        {_num(t, 'b', 'pct_lack_transport', 'pct_lack_transport', 'lacktrpt_crudeprev')},
        {_num(t, 'b', 'pct_mobility_difficulty', 'pct_mobility_difficulty', 'mobility_crudeprev_', 'mobility_crudeprev')},
        {_num(t, 'b', 'pct_age_65_plus', 'pct_age_65_plus')},
        {_num(t, 'b', 'pct_age_17_under', 'pct_age_17_under')},
        {_num(t, 'b', 'pct_limited_english', 'pct_limited_english')},
        {_num(t, 'b', 'pct_no_internet', 'pct_no_internet')},
        {_num(t, 'b', 'centroid_lat', 'centroid_lat', 'latitude', 'lat', sentinel=False)},
        {_num(t, 'b', 'centroid_lon', 'centroid_lon', 'longitude', 'lon', sentinel=False)}
      FROM {_table(t)} b
      WHERE STARTS_WITH({_geo('b')}, @county_fips)
    """
    return _run_bq(sql, {"county_fips": fips})


def fetch_exposure_tracts(county_fips: str | None = None) -> list[dict[str, Any]]:
    """LEFT JOIN from burden_tracts so unmodeled small tracts aren't dropped."""
    fips = (county_fips or SETTINGS.county_fips).zfill(5)
    if _use_mock():
        return [dict(r) for r in MOCK_EXPOSURE_TRACTS]
    t = "exposure_tracts"
    sql = f"""
      SELECT
        {_geo('b')} AS geo_id,
        {_num(t, 'e', 'pm25_mean', 'pm25_mean', 'mean_pm', sentinel=False)},
        {_num(t, 'e', 'pm25_max', 'pm25_max', 'max_pm', sentinel=False)},
        {_num(t, 'e', 'days_over_12', 'days_over_12', sentinel=False)},
        {_num(t, 'e', 'days_over_20', 'days_over_20', sentinel=False)},
        {_num(t, 'e', 'days_over_25', 'days_over_25', sentinel=False)},
        {_num(t, 'e', 'days_over_35', 'days_over_35', sentinel=False)}
      FROM {_table('burden_tracts')} b
      LEFT JOIN {_table(t)} e
        ON {_geo('b')} = {_geo('e')}
      WHERE STARTS_WITH({_geo('b')}, @county_fips)
    """
    return _run_bq(sql, {"county_fips": fips})


def fetch_tract_access(county_fips: str | None = None) -> list[dict[str, Any]]:
    fips = (county_fips or SETTINGS.county_fips).zfill(5)
    if _use_mock():
        return [dict(r) for r in MOCK_TRACT_ACCESS]
    t = "tract_access"
    try:  # an absent shortage_areas table means "no designations here", not a failed plan
        score = _find("shortage_areas", "HPSA_SCORE")
        geo = _find("shortage_areas", "GEO_ID")
        status = _find("shortage_areas", "HPSA_STATUS_DESC")
    except RuntimeError:
        score = geo = status = None
    status_filter = f"AND s.`{status[0]}` != 'Proposed For Withdrawal'" if status else ""
    # shortage_areas is mixed-grain: GEO_ID is an 11-character tract for tract-level designations
    # and the 5-digit county for a county-wide one. Each tract gets its own highest live score
    # (aggregated first, so a tract in two designations never duplicates rows); a county-wide
    # designation applies to every tract. A tract with neither stays NULL: "no active federal
    # designation", which is not the same as "no shortage".
    if score and geo:
        gid = f"TRIM(CAST(s.`{geo[0]}` AS STRING))"
        sc = f"SAFE_CAST(s.`{score[0]}` AS FLOAT64)"
        hpsa_cte = f"""
      hpsa_tract AS (
        SELECT {gid} AS geo_id, MAX({sc}) AS hpsa_tract
        FROM {_table('shortage_areas')} s
        WHERE LENGTH({gid}) = 11 AND {sc} IS NOT NULL {status_filter}
        GROUP BY 1
      ),
      hpsa_county AS (
        SELECT MAX({sc}) AS hpsa_county
        FROM {_table('shortage_areas')} s
        WHERE {gid} = @county_fips AND {sc} IS NOT NULL {status_filter}
      ),"""
        hpsa_cols = """
        GREATEST(COALESCE(h.hpsa_tract, -1), COALESCE(hc.hpsa_county, -1)) AS hpsa_raw"""
        hpsa_join = """
      LEFT JOIN hpsa_tract h ON h.geo_id = a.a_geo
      CROSS JOIN hpsa_county hc"""
    else:
        hpsa_cte, hpsa_cols, hpsa_join = "", "\n        CAST(-1 AS FLOAT64) AS hpsa_raw", ""
    sql = f"""
      WITH {hpsa_cte}
      access AS (
        SELECT {_geo('a')} AS a_geo, a.*
        FROM {_table(t)} a
        WHERE STARTS_WITH({_geo('a')}, @county_fips)
      )
      SELECT
        a.a_geo AS geo_id,
        {_num(t, 'a', 'km_to_any_care', 'km_to_any_care', sentinel=False)},
        {_num(t, 'a', 'km_to_safety_net', 'km_to_safety_net', sentinel=False)},
        {_num(t, 'a', 'extra_km_if_uninsured', 'extra_km_if_uninsured', sentinel=False)},{hpsa_cols}
      FROM access a{hpsa_join}
    """
    rows = _run_bq(sql, {"county_fips": fips})
    for r in rows:
        raw = r.pop("hpsa_raw", None)
        r["hpsa_score"] = raw if raw is not None and raw >= 0 else None
    return rows


def fetch_care_sites_state() -> list[dict[str, Any]]:
    if _use_mock():
        return [dict(r) for r in MOCK_CARE_SITES_STATE]
    t = "care_sites_state"
    lat = _find(t, "lat", "latitude")
    lon = _find(t, "lon", "longitude")
    if not lat or not lon:
        raise RuntimeError(f"{t} has no latitude/longitude columns; reload the data.")
    sql = f"""
      SELECT
        {_str(t, 'c', 'site_name', 'site_name', 'FACILITY_NM', 'SITE_NM', 'name')},
        {_str(t, 'c', 'site_kind', 'site_kind')},
        {_str(t, 'c', 'address', 'address', 'CMS_PROVIDER_ADDRESS', 'SITE_ADDRESS')},
        SAFE_CAST(c.`{lat[0]}` AS FLOAT64) AS lat,
        SAFE_CAST(c.`{lon[0]}` AS FLOAT64) AS lon,
        {_num(t, 'c', 'TOT_OPER_HR_PER_WEEK', 'TOT_OPER_HR_PER_WEEK', sentinel=False)},
        {_str(t, 'c', 'SITE_POP_TYP_DESC', 'SITE_POP_TYP_DESC')}
      FROM {_table(t)} c
      WHERE c.`{lat[0]}` IS NOT NULL AND c.`{lon[0]}` IS NOT NULL
    """
    return _run_bq(sql)


def fetch_disease_weekly(county_fips: str | None = None) -> list[dict[str, Any]]:
    fips_int = int((county_fips or SETTINGS.county_fips).lstrip("0") or "0")
    if _use_mock():
        return build_mock_trends()
    t = "disease_weekly"
    week = _find(t, "week_end")
    if week and week[1] == "STRING":
        week_expr = "SUBSTR(d.week_end, 1, 10)"
    else:
        week_expr = "FORMAT_DATE('%Y-%m-%d', DATE(d.week_end))"
    # fips is STRING or INT64 depending on the loader; compare as an integer either way.
    fips_filter = "SAFE_CAST(d.fips AS INT64) = @county_fips_int" if _find(t, "fips") else "TRUE"
    sql = f"""
      SELECT
        {week_expr} AS week_end,
        {_num(t, 'd', 'percent_visits_covid', 'percent_visits_covid', sentinel=False)},
        {_num(t, 'd', 'percent_visits_influenza', 'percent_visits_influenza', sentinel=False)},
        {_num(t, 'd', 'percent_visits_rsv', 'percent_visits_rsv', sentinel=False)}
      FROM {_table(t)} d
      WHERE {fips_filter}
      ORDER BY d.week_end DESC
      LIMIT 201
    """
    return _run_bq(sql, {"county_fips_int": fips_int})


@lru_cache(maxsize=None)
def fetch_tract_places(county_fips: str | None = None) -> tuple[dict[str, Any], ...]:
    """ZIP code and USPS city for each tract centroid (Census ZCTA boundaries, public domain).

    Used only to give stops a name people recognize. Returns () if the lookup is
    unavailable, so labels fall back to tract numbers instead of failing the plan.
    """
    fips = (county_fips or SETTINGS.county_fips).zfill(5)
    if _use_mock():
        return ()
    t = "burden_tracts"
    lat = _find(t, "centroid_lat", "latitude", "lat")
    lon = _find(t, "centroid_lon", "longitude", "lon")
    if not lat or not lon:
        return ()
    sql = f"""
      SELECT
        {_geo('b')} AS geo_id,
        z.zip_code,
        z.city
      FROM {_table(t)} b
      JOIN `bigquery-public-data.geo_us_boundaries.zip_codes` z
        ON ST_CONTAINS(z.zip_code_geom, ST_GEOGPOINT(SAFE_CAST(b.`{lon[0]}` AS FLOAT64), SAFE_CAST(b.`{lat[0]}` AS FLOAT64)))
      WHERE STARTS_WITH({_geo('b')}, @county_fips)
    """
    try:
        return tuple(_run_bq(sql, {"county_fips": fips}))
    except Exception as exc:  # labels are a convenience; never fail planning over them
        print(f"[van-planner] ZIP lookup unavailable, using tract labels: {exc}")
        return ()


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
