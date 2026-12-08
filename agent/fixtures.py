"""Realistic Cook County, IL (FIPS 17031) fixture data for offline testing before BigQuery/UI."""

from __future__ import annotations

from datetime import date, timedelta


MOCK_BURDEN_TRACTS = [
    {
        "geo_id": "17031836800",
        "neighborhood": "West Garfield Park",
        "svi_total_pop": 3850,
        "pct_uninsured": 22.4,
        "pctile_uninsured": 0.91,
        "pct_checkup": 68.0,
        "pct_diabetes": 16.8,
        "pct_high_bp": 41.2,
        "pct_asthma": 13.1,
        "pct_copd": 9.4,
        "pct_no_vehicle": 38.5,
        "pctile_no_vehicle": 0.95,
        "pct_lack_transport": 24.1,
        "pct_mobility_difficulty": 21.3,
        "pct_age_65_plus": 13.2,
        "pct_age_17_under": 25.8,
        "pct_limited_english": 2.4,
        "pct_no_internet": 26.5,
        "centroid_lat": 41.8805,
        "centroid_lon": -87.7302,
    },
    {
        "geo_id": "17031843900",
        "neighborhood": "Pilsen (Lower West Side)",
        "svi_total_pop": 5200,
        "pct_uninsured": 24.8,
        "pctile_uninsured": 0.94,
        "pct_checkup": 65.5,
        "pct_diabetes": 14.5,
        "pct_high_bp": 29.8,
        "pct_asthma": 10.2,
        "pct_copd": 6.1,
        "pct_no_vehicle": 29.0,
        "pctile_no_vehicle": 0.86,
        "pct_lack_transport": 19.8,
        "pct_mobility_difficulty": 14.2,
        "pct_age_65_plus": 10.5,
        "pct_age_17_under": 23.1,
        "pct_limited_english": 31.4,
        "pct_no_internet": 22.8,
        "centroid_lat": 41.8562,
        "centroid_lon": -87.6615,
    },
    {
        "geo_id": "17031829000",
        "neighborhood": "Ford Heights (South Cook)",
        "svi_total_pop": 1920,
        "pct_uninsured": 23.1,
        "pctile_uninsured": 0.92,
        "pct_checkup": 66.2,
        "pct_diabetes": 18.2,
        "pct_high_bp": 43.5,
        "pct_asthma": 13.8,
        "pct_copd": 10.7,
        "pct_no_vehicle": 34.2,
        "pctile_no_vehicle": 0.92,
        "pct_lack_transport": 26.5,
        "pct_mobility_difficulty": 23.8,
        "pct_age_65_plus": 16.4,
        "pct_age_17_under": 27.0,
        "pct_limited_english": 3.1,
        "pct_no_internet": 29.4,
        "centroid_lat": 41.5086,
        "centroid_lon": -87.5892,
    },
    {
        "geo_id": "17031826800",
        "neighborhood": "Harvey (South Cook)",
        "svi_total_pop": 4650,
        "pct_uninsured": 21.9,
        "pctile_uninsured": 0.89,
        "pct_checkup": 67.8,
        "pct_diabetes": 17.4,
        "pct_high_bp": 40.8,
        "pct_asthma": 12.6,
        "pct_copd": 9.8,
        "pct_no_vehicle": 28.7,
        "pctile_no_vehicle": 0.85,
        "pct_lack_transport": 22.0,
        "pct_mobility_difficulty": 20.1,
        "pct_age_65_plus": 14.8,
        "pct_age_17_under": 26.2,
        "pct_limited_english": 12.2,
        "pct_no_internet": 24.0,
        "centroid_lat": 41.6100,
        "centroid_lon": -87.6467,
    },
    {
        "geo_id": "17031301200",
        "neighborhood": "Little Village (South Lawndale)",
        "svi_total_pop": 6400,
        "pct_uninsured": 27.5,
        "pctile_uninsured": 0.97,
        "pct_checkup": 62.1,
        "pct_diabetes": 15.9,
        "pct_high_bp": 31.2,
        "pct_asthma": 10.8,
        "pct_copd": 6.4,
        "pct_no_vehicle": 26.4,
        "pctile_no_vehicle": 0.82,
        "pct_lack_transport": 21.5,
        "pct_mobility_difficulty": 15.6,
        "pct_age_65_plus": 9.8,
        "pct_age_17_under": 28.4,
        "pct_limited_english": 38.6,
        "pct_no_internet": 25.1,
        "centroid_lat": 41.8445,
        "centroid_lon": -87.7135,
    },
    {
        "geo_id": "17031251900",
        "neighborhood": "Austin (West Side)",
        "svi_total_pop": 5800,
        "pct_uninsured": 18.5,
        "pctile_uninsured": 0.81,
        "pct_checkup": 71.0,
        "pct_diabetes": 15.6,
        "pct_high_bp": 39.4,
        "pct_asthma": 12.9,
        "pct_copd": 8.9,
        "pct_no_vehicle": 25.1,
        "pctile_no_vehicle": 0.80,
        "pct_lack_transport": 18.2,
        "pct_mobility_difficulty": 19.0,
        "pct_age_65_plus": 15.1,
        "pct_age_17_under": 24.0,
        "pct_limited_english": 3.8,
        "pct_no_internet": 19.7,
        "centroid_lat": 41.8942,
        "centroid_lon": -87.7648,
    },
    {
        "geo_id": "17031460500",
        "neighborhood": "South Chicago",
        "svi_total_pop": 4100,
        "pct_uninsured": 19.8,
        "pctile_uninsured": 0.84,
        "pct_checkup": 69.5,
        "pct_diabetes": 16.2,
        "pct_high_bp": 38.7,
        "pct_asthma": 12.1,
        "pct_copd": 9.1,
        "pct_no_vehicle": 31.0,
        "pctile_no_vehicle": 0.88,
        "pct_lack_transport": 20.4,
        "pct_mobility_difficulty": 18.5,
        "pct_age_65_plus": 14.3,
        "pct_age_17_under": 25.5,
        "pct_limited_english": 14.5,
        "pct_no_internet": 21.8,
        "centroid_lat": 41.7395,
        "centroid_lon": -87.5542,
    },
    {
        "geo_id": "17031814500",
        "neighborhood": "Cicero Border (West Cook)",
        "svi_total_pop": 4950,
        "pct_uninsured": 23.6,
        "pctile_uninsured": 0.93,
        "pct_checkup": 64.9,
        "pct_diabetes": 14.9,
        "pct_high_bp": 30.4,
        "pct_asthma": 10.0,
        "pct_copd": 6.2,
        "pct_no_vehicle": 22.8,
        "pctile_no_vehicle": 0.78,
        "pct_lack_transport": 17.5,
        "pct_mobility_difficulty": 13.8,
        "pct_age_65_plus": 9.2,
        "pct_age_17_under": 29.0,
        "pct_limited_english": 34.2,
        "pct_no_internet": 20.4,
        "centroid_lat": 41.8442,
        "centroid_lon": -87.7539,
    },
]

MOCK_TRACT_ACCESS = [
    {"geo_id": "17031836800", "km_to_any_care": 1.8, "km_to_safety_net": 5.4, "extra_km_if_uninsured": 3.6, "hpsa_score": 18},
    {"geo_id": "17031843900", "km_to_any_care": 1.4, "km_to_safety_net": 4.8, "extra_km_if_uninsured": 3.4, "hpsa_score": 16},
    {"geo_id": "17031829000", "km_to_any_care": 4.2, "km_to_safety_net": 11.6, "extra_km_if_uninsured": 7.4, "hpsa_score": 21},
    {"geo_id": "17031826800", "km_to_any_care": 2.9, "km_to_safety_net": 8.2, "extra_km_if_uninsured": 5.3, "hpsa_score": 19},
    {"geo_id": "17031301200", "km_to_any_care": 1.6, "km_to_safety_net": 5.1, "extra_km_if_uninsured": 3.5, "hpsa_score": 17},
    {"geo_id": "17031251900", "km_to_any_care": 1.5, "km_to_safety_net": 3.8, "extra_km_if_uninsured": 2.3, "hpsa_score": 15},
    {"geo_id": "17031460500", "km_to_any_care": 2.3, "km_to_safety_net": 7.1, "extra_km_if_uninsured": 4.8, "hpsa_score": 18},
    {"geo_id": "17031814500", "km_to_any_care": 1.2, "km_to_safety_net": 4.6, "extra_km_if_uninsured": 3.4, "hpsa_score": 14},
]

MOCK_CARE_SITES_STATE = [
    {
        "site_name": "Erie Westside Health Center",
        "site_kind": "FQHC",
        "address": "4210 W Division St, Chicago, IL",
        "lat": 41.9028,
        "lon": -87.7318,
        "TOT_OPER_HR_PER_WEEK": 48,
        "SITE_POP_TYP_DESC": "General Community; Sliding-Fee",
    },
    {
        "site_name": "Alivio Medical Center - Morgan",
        "site_kind": "FQHC",
        "address": "966 W 21st St, Chicago, IL",
        "lat": 41.8541,
        "lon": -87.6510,
        "TOT_OPER_HR_PER_WEEK": 44,
        "SITE_POP_TYP_DESC": "General Community; Bilingual",
    },
    {
        "site_name": "Aunt Martha's South Holland Clinic",
        "site_kind": "FQHC",
        "address": "52 W 162nd St, South Holland, IL",
        "lat": 41.6012,
        "lon": -87.6190,
        "TOT_OPER_HR_PER_WEEK": 40,
        "SITE_POP_TYP_DESC": "General Community; School-Based Link",
    },
    {
        "site_name": "VNA Health Care - Berwyn/Cicero Border",
        "site_kind": "FQHC",
        "address": "6401 W Cermak Rd, Berwyn, IL",
        "lat": 41.8505,
        "lon": -87.7830,
        "TOT_OPER_HR_PER_WEEK": 42,
        "SITE_POP_TYP_DESC": "General Community; Public Housing Outreach",
    },
    {
        "site_name": "TCA Health - Roseland/Altgeld",
        "site_kind": "FQHC",
        "address": "1029 E 130th St, Chicago, IL",
        "lat": 41.6592,
        "lon": -87.5968,
        "TOT_OPER_HR_PER_WEEK": 40,
        "SITE_POP_TYP_DESC": "Public Housing; Homeless Outreach",
    },
]


def build_mock_trends() -> list[dict]:
    """~3 years of weekly mock HSA data with winter flu/RSV seasons, ending in a mild RSV uptick.

    Newest week first, like the BigQuery query. Seasonal shapes are illustrative, not real data.
    """
    import math

    end = date(2026, 12, 19)
    weeks = 156
    rows = []
    for i in range(weeks):
        wk = end - timedelta(weeks=weeks - 1 - i)
        doy = wk.timetuple().tm_yday
        winter = math.cos(2 * math.pi * (doy - 20) / 365.0)      # peaks around Jan 20
        late_fall = math.cos(2 * math.pi * (doy - 350) / 365.0)  # peaks mid-December
        summer = math.cos(2 * math.pi * (doy - 225) / 365.0)     # peaks mid-August
        covid = 1.2 + 0.35 * max(0.0, winter) + 0.25 * max(0.0, summer)
        flu = 0.3 + 2.2 * max(0.0, winter) ** 3
        rsv = 0.2 + 1.1 * max(0.0, late_fall) ** 4
        if i >= weeks - 3:  # recent upward slope in RSV for the trend alert
            rsv += 0.35 * (i - (weeks - 4))
        rows.append({
            "week_end": wk.isoformat(),
            "percent_visits_covid": round(covid, 2),
            "percent_visits_influenza": round(flu, 2),
            "percent_visits_rsv": round(rsv, 2),
        })
    return list(reversed(rows))


MOCK_ACS_DEMOGRAPHICS = [
    {"geo_id": "17031836800", "total_pop": 3850, "white_pop": 110, "black_pop": 3510, "hispanic_pop": 180, "asian_pop": 20},
    {"geo_id": "17031843900", "total_pop": 5200, "white_pop": 620, "black_pop": 190, "hispanic_pop": 4260, "asian_pop": 90},
    {"geo_id": "17031829000", "total_pop": 1920, "white_pop": 45, "black_pop": 1780, "hispanic_pop": 75, "asian_pop": 5},
    {"geo_id": "17031826800", "total_pop": 4650, "white_pop": 140, "black_pop": 3180, "hispanic_pop": 1240, "asian_pop": 30},
    {"geo_id": "17031301200", "total_pop": 6400, "white_pop": 240, "black_pop": 310, "hispanic_pop": 5760, "asian_pop": 45},
    {"geo_id": "17031251900", "total_pop": 5800, "white_pop": 260, "black_pop": 4620, "hispanic_pop": 810, "asian_pop": 55},
    {"geo_id": "17031460500", "total_pop": 4100, "white_pop": 180, "black_pop": 2650, "hispanic_pop": 1210, "asian_pop": 25},
    {"geo_id": "17031814500", "total_pop": 4950, "white_pop": 320, "black_pop": 210, "hispanic_pop": 4310, "asian_pop": 65},
]

# 12 km modeling grid wearing 11-digit tract IDs (narrow ~5-9% spread across Cook County)
MOCK_EXPOSURE_TRACTS = [
    {"geo_id": "17031836800", "pm25_mean": 9.62, "pm25_max": 28.4, "days_over_12": 42, "days_over_20": 6, "days_over_25": 2, "days_over_35": 0},
    {"geo_id": "17031843900", "pm25_mean": 9.75, "pm25_max": 29.1, "days_over_12": 44, "days_over_20": 7, "days_over_25": 2, "days_over_35": 0},
    {"geo_id": "17031829000", "pm25_mean": 9.31, "pm25_max": 26.8, "days_over_12": 39, "days_over_20": 5, "days_over_25": 1, "days_over_35": 0},
    {"geo_id": "17031826800", "pm25_mean": 9.40, "pm25_max": 27.2, "days_over_12": 40, "days_over_20": 5, "days_over_25": 1, "days_over_35": 0},
    {"geo_id": "17031301200", "pm25_mean": 9.68, "pm25_max": 28.9, "days_over_12": 43, "days_over_20": 6, "days_over_25": 2, "days_over_35": 0},
    {"geo_id": "17031251900", "pm25_mean": 9.54, "pm25_max": 27.9, "days_over_12": 41, "days_over_20": 6, "days_over_25": 1, "days_over_35": 0},
    {"geo_id": "17031460500", "pm25_mean": 9.81, "pm25_max": 29.5, "days_over_12": 45, "days_over_20": 7, "days_over_25": 2, "days_over_35": 0},
    {"geo_id": "17031814500", "pm25_mean": 9.58, "pm25_max": 28.0, "days_over_12": 41, "days_over_20": 6, "days_over_25": 1, "days_over_35": 0},
]
