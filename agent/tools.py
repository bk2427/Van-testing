"""Deterministic Python & SQL tools for Van Planner.

Ground rule: Python & SQL compute every number. Gemini explains, judges, and writes.
"""

from __future__ import annotations

import calendar
import math
import statistics
from datetime import date
from typing import Any

from .config import SETTINGS, WEIGHTS
from .data_client import (
    fetch_acs_demographics,
    fetch_tract_places,
    fetch_care_sites_state,
    fetch_disease_weekly,
    fetch_exposure_tracts,
    fetch_tract_access,
    fetch_tract_burden,
)
from .places import build_labels


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _rank_normalize(values: list[float | None], reverse: bool = False) -> list[float]:
    """Rank-normalize non-null values to [0.0, 1.0]; None maps to 0.5 (neutral)."""
    indexed = [(i, v) for i, v in enumerate(values) if v is not None]
    if not indexed:
        return [0.0] * len(values)
    indexed.sort(key=lambda x: x[1], reverse=reverse)
    n = len(indexed)
    out = [0.5] * len(values)
    for rank, (orig_idx, _) in enumerate(indexed):
        out[orig_idx] = rank / (n - 1) if n > 1 else 1.0
    return out


def saturdays_in_month(month_str: str) -> list[str]:
    """Parse 'YYYY-MM' (or 'January 2027') and return up to 4 Saturday ISO dates."""
    s = month_str.strip()
    if "-" in s and len(s) >= 7:
        year, month = int(s[:4]), int(s[5:7])
    else:
        parts = s.split()
        month_names = {m.lower(): idx for idx, m in enumerate(calendar.month_name) if m}
        month = month_names[parts[0].lower()]
        year = int(parts[1]) if len(parts) > 1 else 2027
    cal = calendar.monthcalendar(year, month)
    sats = [date(year, month, week[calendar.SATURDAY]).isoformat() for week in cal if week[calendar.SATURDAY] != 0]
    return sats[:4]


_SCORE_CACHE: dict[str, dict[str, Any]] = {}


def score_tracts(county_fips: str | None = None) -> dict[str, Any]:
    """Cached wrapper: the source tables are static snapshots, so score each county once per process."""
    fips = (county_fips or SETTINGS.county_fips).zfill(5)
    if fips not in _SCORE_CACHE:
        _SCORE_CACHE[fips] = _score_tracts(fips)
    return _SCORE_CACHE[fips]


SAFETY_NET_KINDS = {"FQHC", "Health Center site"}  # same definition tract_access uses


def _safety_net_sites(sites: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Clinics that see uninsured patients on a sliding scale. Falls back to every site only if
    the loader left site_kind empty, so a schema gap never empties the border check."""
    sn = [s for s in sites if (s.get("site_kind") or "") in SAFETY_NET_KINDS]
    return sn or sites


def _score_tracts(county_fips: str | None = None) -> dict[str, Any]:
    """Compute the 40 / 35 / 25 Need Score for every residential tract in the county.

    - 40% Unmet Care Need (uninsured 18-64, missed checkups, diabetes, high BP, asthma, COPD)
    - 35% Safety-Net Access Gap: border-checked km to a safety-net clinic + extra km if uninsured,
      plus the tract's own federal HPSA score (20% of the pillar) when the county has live designations
    - 25% Mobility Barrier (no_vehicle, lack_transport, mobility_crudeprev_)

    Tracts with fewer than SETTINGS.min_residents residents (parks, airports, industrial land) are
    left out: there is nobody there to serve, and their rates are unstable.
    """
    burden = fetch_tract_burden(county_fips)
    access = {r["geo_id"]: r for r in fetch_tract_access(county_fips)}
    sites = _safety_net_sites(fetch_care_sites_state())
    radius = SETTINGS.supply_radius_km

    merged: list[dict[str, Any]] = []
    excluded_low_pop: list[str] = []
    for b in burden:
        gid = b["geo_id"]
        pop = b.get("svi_total_pop")
        if pop is not None and pop < SETTINGS.min_residents:
            excluded_low_pop.append(gid)
            continue
        a = access.get(gid, {})
        lat, lon = b.get("centroid_lat"), b.get("centroid_lon")

        # Border check against care_sites_state: the nearest safety-net clinic may sit across the county line.
        km_in_county = a.get("km_to_safety_net")
        km_sn = km_in_county
        nearest_site_name = None
        sites_5km, hours_5km = None, None
        if lat is not None and lon is not None and sites:
            dists = [(_haversine_km(lat, lon, st["lat"], st["lon"]), st) for st in sites]
            state_min, nearest = min(dists, key=lambda x: x[0])
            nearest_site_name = nearest.get("site_name")
            if km_sn is None or state_min < km_sn:
                km_sn = round(state_min, 2)
            near = [st for d, st in dists if d <= radius]
            sites_5km = len(near)
            hours_5km = round(sum(float(st.get("TOT_OPER_HR_PER_WEEK") or 0) for st in near), 1)
        saved = round(km_in_county - km_sn, 2) if (km_in_county is not None and km_sn is not None) else 0.0

        km_any = a.get("km_to_any_care")
        extra_km = max(0.0, round((km_sn or 0.0) - (km_any or 0.0), 2)) if km_sn is not None else a.get("extra_km_if_uninsured")

        merged.append({
            **b,
            "nearest_site_name": nearest_site_name,
            "km_to_any_care": km_any,
            "km_to_safety_net": km_sn,
            "km_to_safety_net_in_county": km_in_county,
            "cross_border_km_saved": max(0.0, saved),
            "border_clinic_closer": saved >= SETTINGS.border_flag_km,
            "extra_km_if_uninsured": extra_km,
            "safety_net_sites_5km": sites_5km,
            "safety_net_hours_5km": hours_5km,
            "hpsa_score": a.get("hpsa_score"),
            "hpsa_designated": a.get("hpsa_score") is not None,
        })

    county_has_hpsa = any(r["hpsa_designated"] for r in merged)

    # Normalize each sub-metric to [0, 1] inside its pillar
    n_unins = _rank_normalize([r.get("pct_uninsured") for r in merged])
    n_check = _rank_normalize([r.get("pct_checkup") for r in merged], reverse=True)  # low checkup = bad
    n_diab = _rank_normalize([r.get("pct_diabetes") for r in merged])
    n_bp = _rank_normalize([r.get("pct_high_bp") for r in merged])
    n_asth = _rank_normalize([r.get("pct_asthma") for r in merged])
    n_copd = _rank_normalize([r.get("pct_copd") for r in merged])

    n_km_sn = _rank_normalize([r.get("km_to_safety_net") for r in merged])
    n_gap = _rank_normalize([r.get("extra_km_if_uninsured") for r in merged])

    n_noveh = _rank_normalize([r.get("pct_no_vehicle") for r in merged])
    n_lacktr = _rank_normalize([r.get("pct_lack_transport") for r in merged])
    n_mob = _rank_normalize([r.get("pct_mobility_difficulty") for r in merged])

    scored = []
    for i, r in enumerate(merged):
        unmet_need = (n_unins[i] + n_check[i] + n_diab[i] + n_bp[i] + n_asth[i] + n_copd[i]) / 6.0
        if county_has_hpsa:
            # Federal HPSA score (0-25) folds in provider ratio, poverty and travel time. An
            # undesignated tract counts as 0 here, but is reported as "no designation", not "no shortage".
            hpsa_norm = min(1.0, max(0.0, float(r.get("hpsa_score") or 0) / 25.0))
            w = SETTINGS.hpsa_access_weight
            access_gap = (1 - w) * (n_km_sn[i] + n_gap[i]) / 2.0 + w * hpsa_norm
        else:
            access_gap = (n_km_sn[i] + n_gap[i]) / 2.0
        mobility = (n_noveh[i] + n_lacktr[i] + n_mob[i]) / 3.0
        need_score = round(
            WEIGHTS.unmet_need * unmet_need
            + WEIGHTS.access_gap * access_gap
            + WEIGHTS.mobility_barrier * mobility,
            4,
        )
        pop = r.get("svi_total_pop") or 0
        unins_pct = r.get("pct_uninsured") or 0.0
        est_uninsured_pop = int(round(pop * (unins_pct / 100.0)))
        reach_score = round(need_score * math.log1p(max(1, est_uninsured_pop)), 4)

        scored.append({
            **r,
            "pillar_unmet_need": round(unmet_need, 4),
            "pillar_access_gap": round(access_gap, 4),
            "pillar_mobility": round(mobility, 4),
            "need_score": need_score,
            "est_uninsured_pop": est_uninsured_pop,
            "reach_score": reach_score,
            # Share of county tracts this tract is worse off than (0-1), for plain-language "why".
            "county_pctile": {
                "uninsured": round(n_unins[i], 2),
                "missed_checkup": round(n_check[i], 2),
                "chronic": round((n_diab[i] + n_bp[i]) / 2.0, 2),
                "safety_net_km": round(n_km_sn[i], 2),
                "no_vehicle": round(n_noveh[i], 2),
            },
        })

    scored.sort(key=lambda x: x["need_score"], reverse=True)
    labels = build_labels(scored, fetch_tract_places(county_fips), county_fips or SETTINGS.county_fips)
    for rank, t in enumerate(scored, start=1):
        t["county_rank"] = rank
        place = labels.get(t["geo_id"], {})
        t["neighborhood"] = place.get("name") or t.get("neighborhood") or t["geo_id"]
        t["zip_code"] = place.get("zip_code")
        t["tract_number"] = place.get("tract")
    return {
        "scale": "census_tract",
        "weights": {"unmet_need": WEIGHTS.unmet_need, "access_gap": WEIGHTS.access_gap, "mobility_barrier": WEIGHTS.mobility_barrier},
        "tract_count": len(scored),
        "tracts": scored,
        "data_guards": {
            "min_residents": SETTINGS.min_residents,
            "excluded_low_population_tracts": len(excluded_low_pop),
            "hpsa_in_access_pillar": county_has_hpsa,
            "hpsa_designated_tracts": sum(1 for r in scored if r["hpsa_designated"]),
            "border_clinic_closer_tracts": sum(1 for r in scored if r["border_clinic_closer"]),
        },
    }


def _standing(p: float) -> str:
    """0.97 -> 'top 3% of county tracts'; the single worst tract -> 'highest in the county'."""
    if p >= 0.995:
        return "highest in the county"
    return f"top {max(1, math.ceil((1 - p) * 100))}% of county tracts"


def why_selected(tract: dict[str, Any], limit: int = 3) -> list[str]:
    """Plain-language reasons a tract ranks high, strongest first (only where it is top-30% in county)."""
    p = tract.get("county_pctile") or {}
    reasons: list[tuple[float, str]] = []

    def add(key: str, text: str) -> None:
        val = p.get(key)
        if val is not None and val >= 0.70:
            reasons.append((val, f"{text} ({_standing(val)})"))

    if tract.get("pct_uninsured") is not None:
        add("uninsured", f"{tract['pct_uninsured']}% of adults 18-64 are uninsured")
    if tract.get("pct_checkup") is not None:
        add("missed_checkup", f"only {tract['pct_checkup']}% had a routine checkup last year")
    if tract.get("pct_high_bp") is not None:
        add("chronic", f"high blood pressure {tract['pct_high_bp']}%, diabetes {tract.get('pct_diabetes')}%")
    if tract.get("km_to_safety_net") is not None:
        add("safety_net_km", f"{tract['km_to_safety_net']} km to the nearest clinic that serves uninsured patients")
    if tract.get("pct_no_vehicle") is not None:
        add("no_vehicle", f"{tract['pct_no_vehicle']}% of households have no car")
    hpsa = tract.get("hpsa_score")
    if hpsa is not None and hpsa >= 14:
        reasons.append((0.70 + hpsa / 100.0, f"federally designated primary-care shortage area (HPSA score {int(hpsa)} of 25)"))

    reasons.sort(key=lambda r: r[0], reverse=True)
    out = [r[1] for r in reasons[:limit]]
    if not out:
        out = ["Scores moderately high on several measures at once rather than extreme on one"]
    return [o[0].upper() + o[1:] for o in out]


def _close_calls(stops: list[dict[str, Any]], runners_up: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Runners-up that missed the cut by less than the modeled-uncertainty margin."""
    if not stops:
        return []
    cutoff = min(s["adjusted_score"] for s in stops)
    last = min(stops, key=lambda s: s["adjusted_score"])
    calls = []
    for r in runners_up:
        if r.get("reason_code") != "rank":
            continue
        diff = round(cutoff - r["adjusted_score"], 4)
        if 0 <= diff < SETTINGS.tie_score_delta:
            calls.append({
                "tract_a": last["geo_id"],
                "name_a": last.get("neighborhood", last["geo_id"]),
                "tract_b": r["geo_id"],
                "name_b": r.get("neighborhood", r["geo_id"]),
                "score_diff": diff,
                "reason": (
                    f"{r.get('neighborhood', r['geo_id'])} scored within {diff:.3f} of "
                    f"{last.get('neighborhood', last['geo_id'])}, inside the data's margin of error."
                ),
            })
    return calls


NEED_MEASURES = [
    # key, label, unit, higher_is_worse
    ("pct_uninsured", "Adults 18-64 without health insurance", "%", True),
    ("pct_checkup", "Adults who had a routine checkup last year", "%", False),
    ("pct_high_bp", "Adults with high blood pressure", "%", True),
    ("pct_diabetes", "Adults with diabetes", "%", True),
    ("km_to_safety_net", "Distance to a clinic that serves uninsured patients", " km", True),
    ("pct_no_vehicle", "Households without a car", "%", True),
    ("pct_age_65_plus", "Residents 65 and older", "%", True),
    ("pct_limited_english", "Households with limited English", "%", True),
    ("pct_no_internet", "Households without internet", "%", True),
]


def _need_profile(rows: list[dict[str, Any]], county: dict[str, Any] | None = None) -> dict[str, Any]:
    """Average of each need measure across `rows`; with `county`, also how the plan compares."""
    out: dict[str, Any] = {}
    for key, label, unit, worse_high in NEED_MEASURES:
        vals = [r[key] for r in rows if r.get(key) is not None]
        avg = round(statistics.mean(vals), 1) if vals else None
        entry: dict[str, Any] = {"label": label, "unit": unit, "avg": avg, "higher_is_worse": worse_high}
        if county is not None:
            c = county.get(key, {}).get("avg")
            entry["county_avg"] = c
            if avg is not None and c:
                ratio = round(avg / c, 2)
                entry["ratio_to_county"] = ratio
                entry["more_need_than_county"] = ratio > 1 if worse_high else ratio < 1
        out[key] = entry
    if county is not None:
        pop = sum(int(r.get("svi_total_pop") or 0) for r in rows)
        out["_people"] = {
            "residents": pop,
            "uninsured_adults": sum(int(r.get("est_uninsured_pop") or 0) for r in rows),
            "seniors_65_plus": int(round(sum((r.get("svi_total_pop") or 0) * (r.get("pct_age_65_plus") or 0) / 100 for r in rows))),
        }
    return out


def _assign_dates(
    chosen: list[dict[str, Any]],
    dates: list[str],
    seasonal: dict[str, Any] | None,
) -> tuple[dict[str, str], dict[str, str]]:
    """Map each chosen tract to a Saturday.

    Default: rank order (best stop first). In respiratory season, the stops with the
    highest modeled asthma + COPD rates go on the Saturdays that have historically seen
    the most respiratory ER visits in the region.
    """
    date_for = {t["geo_id"]: dates[i % len(dates)] for i, t in enumerate(chosen)}
    notes: dict[str, str] = {}
    weights = (seasonal or {}).get("saturday_respiratory_index") or {}
    if not (seasonal and seasonal.get("respiratory_season") and weights):
        return date_for, notes

    usable = [d for d in dates if d in weights][: len(chosen)]
    if len(usable) < len(chosen):
        return date_for, notes
    by_weight = sorted(usable, key=lambda d: weights[d], reverse=True)

    def resp(t: dict[str, Any]) -> float:
        return float(t.get("pct_asthma") or 0) + float(t.get("pct_copd") or 0)

    by_resp = sorted(chosen, key=resp, reverse=True)
    for t, d in zip(by_resp, by_weight):
        date_for[t["geo_id"]] = d
    top = by_resp[0]
    notes[top["geo_id"]] = (
        f"Scheduled on {date.fromisoformat(by_weight[0]).strftime('%B %-d')}, historically the busiest respiratory week of the month in this region, "
        f"because it has the highest modeled asthma + COPD rate of the four stops."
    )
    return date_for, notes


def check_ties(scored_tracts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Flag adjacent ranked tracts whose score delta is within tolerance."""
    ordered = sorted(scored_tracts, key=lambda x: x["need_score"], reverse=True)
    ties = []
    for i in range(len(ordered) - 1):
        a, b = ordered[i], ordered[i + 1]
        diff = abs(a["need_score"] - b["need_score"])
        if diff < SETTINGS.tie_score_delta:
            ties.append({
                "tract_a": a["geo_id"],
                "name_a": a.get("neighborhood", a["geo_id"]),
                "tract_b": b["geo_id"],
                "name_b": b.get("neighborhood", b["geo_id"]),
                "score_diff": round(diff, 4),
                "reason": f"Need scores differ by {diff:.4f} (< {SETTINGS.tie_score_delta}), within modeled uncertainty.",
            })
    return ties


def build_schedules(
    month: str,
    scored_tracts: list[dict[str, Any]],
    field_inputs: list[dict[str, Any]] | None = None,
    seasonal: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build Plan A (Severity-First) and Plan B (Reach-Weighted) for 4 Saturdays.

    `seasonal` (from seasonal_outlook) only affects WHEN each chosen stop happens, never
    WHICH tracts are chosen: regional ER data cannot rank neighborhoods.
    """
    dates = saturdays_in_month(month)
    notes = field_inputs or []

    excluded_tracts = {n["geo_id"] for n in notes if n.get("rule_type") == "exclude" and n.get("geo_id")}
    blocked_dates = {n["date"] for n in notes if n.get("rule_type") == "logistics" and n.get("date")}
    # A confirmed "low turnout" note lowers priority the same way an explicit penalty does.
    penalties: dict[str, float] = {}
    for n in notes:
        if n.get("rule_type") in ("penalize", "low_turnout") and n.get("geo_id"):
            penalties[n["geo_id"]] = penalties.get(n["geo_id"], 0.0) + float(n.get("penalty", 0.15))

    # Data-driven minimum spacing: MAX(2.5 km, median safety-net distance)
    dists = [t["km_to_safety_net"] for t in scored_tracts if t.get("km_to_safety_net") is not None]
    min_spacing_km = round(max(SETTINGS.min_spacing_floor_km, statistics.median(dists) if dists else 2.5), 2)

    def _pick_four(sort_key: str) -> list[dict[str, Any]]:
        candidates = []
        for t in scored_tracts:
            if t["geo_id"] in excluded_tracts:
                continue
            adj = dict(t)
            adj["adjusted_score"] = round(adj[sort_key] - penalties.get(adj["geo_id"], 0.0), 4)
            candidates.append(adj)
        candidates.sort(key=lambda x: x["adjusted_score"], reverse=True)

        chosen: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        for rank_idx, c in enumerate(candidates, start=1):
            if len(chosen) >= len(dates):
                skipped.append({
                    "rank": rank_idx,
                    "geo_id": c["geo_id"],
                    "neighborhood": c.get("neighborhood", c["geo_id"]),
                    "need_score": c["need_score"],
                    "adjusted_score": c["adjusted_score"],
                    "est_uninsured_pop": c["est_uninsured_pop"],
                    "km_to_safety_net": c.get("km_to_safety_net"),
                    "nearest_site_name": c.get("nearest_site_name"),
                    "centroid_lat": c.get("centroid_lat"),
                    "centroid_lon": c.get("centroid_lon"),
                    "reason_code": "rank",
                    "why_not_selected": f"Ranked #{rank_idx} in this plan's order; only {len(dates)} Saturdays are available.",
                })
                continue
            lat, lon = c.get("centroid_lat"), c.get("centroid_lon")
            close_to = None
            if lat is not None and lon is not None:
                for p in chosen:
                    if p.get("centroid_lat") is not None and _haversine_km(lat, lon, p["centroid_lat"], p["centroid_lon"]) < min_spacing_km:
                        close_to = p.get("neighborhood", p["geo_id"])
                        break
            if close_to:
                skipped.append({
                    "rank": rank_idx,
                    "geo_id": c["geo_id"],
                    "neighborhood": c.get("neighborhood", c["geo_id"]),
                    "need_score": c["need_score"],
                    "adjusted_score": c["adjusted_score"],
                    "est_uninsured_pop": c["est_uninsured_pop"],
                    "km_to_safety_net": c.get("km_to_safety_net"),
                    "nearest_site_name": c.get("nearest_site_name"),
                    "centroid_lat": c.get("centroid_lat"),
                    "centroid_lon": c.get("centroid_lon"),
                    "reason_code": "spacing",
                    "why_not_selected": f"Less than {min_spacing_km} km from {close_to}, which is already a stop, so the van would serve the same area twice.",
                })
                continue
            chosen.append(c)

        available_dates = [d for d in dates if d not in blocked_dates] or dates
        date_for, timing_note = _assign_dates(chosen, available_dates, seasonal)
        stops = []
        for idx, tract in enumerate(chosen):
            sat_date = date_for[tract["geo_id"]]
            stops.append({
                "saturday_index": idx + 1,
                "date": sat_date,
                "geo_id": tract["geo_id"],
                "neighborhood": tract.get("neighborhood", tract["geo_id"]),
                "nearest_site_name": tract.get("nearest_site_name"),
                "county_rank": tract.get("county_rank"),
                "why_selected": why_selected(tract),
                "need_score": tract["need_score"],
                "adjusted_score": tract["adjusted_score"],
                "est_uninsured_pop": tract["est_uninsured_pop"],
                "pct_uninsured": tract.get("pct_uninsured"),
                "pct_checkup": tract.get("pct_checkup"),
                "km_to_safety_net": tract.get("km_to_safety_net"),
                "extra_km_if_uninsured": tract.get("extra_km_if_uninsured"),
                "pct_no_vehicle": tract.get("pct_no_vehicle"),
                "pct_lack_transport": tract.get("pct_lack_transport"),
                "pct_mobility_difficulty": tract.get("pct_mobility_difficulty"),
                "pct_limited_english": tract.get("pct_limited_english"),
                "pct_no_internet": tract.get("pct_no_internet"),
                "pct_age_65_plus": tract.get("pct_age_65_plus"),
                "pct_age_17_under": tract.get("pct_age_17_under"),
                "pct_diabetes": tract.get("pct_diabetes"),
                "pct_high_bp": tract.get("pct_high_bp"),
                "pct_asthma": tract.get("pct_asthma"),
                "pct_copd": tract.get("pct_copd"),
                "hpsa_score": tract.get("hpsa_score"),
                "hpsa_designated": tract.get("hpsa_designated", False),
                "km_to_safety_net_in_county": tract.get("km_to_safety_net_in_county"),
                "cross_border_km_saved": tract.get("cross_border_km_saved"),
                "border_clinic_closer": tract.get("border_clinic_closer", False),
                "safety_net_sites_5km": tract.get("safety_net_sites_5km"),
                "safety_net_hours_5km": tract.get("safety_net_hours_5km"),
                "centroid_lat": tract.get("centroid_lat"),
                "centroid_lon": tract.get("centroid_lon"),
                "zip_code": tract.get("zip_code"),
                "tract_number": tract.get("tract_number"),
                "svi_total_pop": tract.get("svi_total_pop"),
                "timing_note": timing_note.get(tract["geo_id"]),
                "operational_profile": stop_operational_profile(tract),
                "scale": "census_tract (distances: straight-line upper bound to nearest federally recognized site)",
            })
        stops.sort(key=lambda s: s["date"])
        for i, s in enumerate(stops, start=1):
            s["saturday_index"] = i
        return stops, skipped[:6]

    plan_a, runners_up_a = _pick_four("need_score")
    plan_b, runners_up_b = _pick_four("reach_score")

    # Only ties that could change a decision: runners-up within the margin of the last stop.
    ties: list[dict[str, Any]] = []
    seen = set()
    for c in _close_calls(plan_a, runners_up_a) + _close_calls(plan_b, runners_up_b):
        if c["tract_b"] not in seen:
            seen.add(c["tract_b"])
            ties.append(c)

    def _stats(stops: list[dict[str, Any]]) -> dict[str, Any]:
        if not stops:
            return {"total_est_uninsured_reached": 0, "avg_need_score": None, "avg_km_to_safety_net": None}
        kms = [s["km_to_safety_net"] for s in stops if s.get("km_to_safety_net") is not None]
        return {
            "total_est_uninsured_reached": sum(s["est_uninsured_pop"] for s in stops),
            "avg_need_score": round(statistics.mean(s["need_score"] for s in stops), 3),
            "avg_km_to_safety_net": round(statistics.mean(kms), 2) if kms else None,
        }

    stats_a, stats_b = _stats(plan_a), _stats(plan_b)
    county_profile = _need_profile(scored_tracts)
    shared = sorted({s["geo_id"] for s in plan_a} & {s["geo_id"] for s in plan_b})
    reach_diff = stats_b["total_est_uninsured_reached"] - stats_a["total_est_uninsured_reached"]

    return {
        "month": month,
        "min_spacing_km": min_spacing_km,
        "tract_count": len(scored_tracts),
        "applied_field_inputs": notes,
        "seasonal": seasonal,
        "ties_detected": ties,
        "comparison": {
            "shared_stop_ids": shared,
            "shared_stop_count": len(shared),
            "reach_difference_b_minus_a": reach_diff,
            "summary": (
                f"The plans share {len(shared)} of {len(plan_a)} stops. "
                + (f"Plan B covers about {reach_diff:,} more uninsured adults, while Plan A goes to places with "
                   f"a higher average need score ({stats_a['avg_need_score']} vs {stats_b['avg_need_score']})."
                   if reach_diff > 0 else
                   f"Plan A covers about {-reach_diff:,} more uninsured adults and Plan A's average need score is "
                   f"{stats_a['avg_need_score']} vs {stats_b['avg_need_score']} for Plan B."
                   if reach_diff < 0 else
                   "Both plans cover the same number of uninsured adults.")
            ),
        },
        "plan_a_severity_first": {
            "label": "Plan A — Severity-First (protects highest-deprivation pockets)",
            "short_name": "Highest need first",
            "summary": (
                f"Picks the {len(plan_a)} neighborhoods with the highest need scores out of {len(scored_tracts):,} in the county, "
                f"keeping stops at least {min_spacing_km} km apart. Best if your goal is to reach the hardest-hit places, "
                "even if fewer people live there."
            ),
            **stats_a,
            "need_profile": _need_profile(plan_a, county_profile),
            "stops": plan_a,
            "runners_up": runners_up_a,
        },
        "plan_b_reach_weighted": {
            "label": "Plan B — Reach-Weighted (balances severity with population reached)",
            "short_name": "Most people reached",
            "summary": (
                "Still favors high-need neighborhoods, but gives extra weight to places with more uninsured adults, "
                "so each Saturday can serve more people. Best if you want the most screenings from four visits."
            ),
            **stats_b,
            "need_profile": _need_profile(plan_b, county_profile),
            "stops": plan_b,
            "runners_up": runners_up_b,
        },
    }


def trend_summary(county_fips: str | None = None) -> dict[str, Any]:
    """Compute 201-week HSA statistical baseline (trailing 8-week mean + 1.5 SD)."""
    rows = fetch_disease_weekly(county_fips)
    if not rows:
        return {"scale": "multi_county_hsa_regional", "usable_weeks": 0, "escalate": False}

    viruses = {
        "covid": "percent_visits_covid",
        "influenza": "percent_visits_influenza",
        "rsv": "percent_visits_rsv",
    }
    results = {}
    escalate_reasons = []
    for name, col in viruses.items():
        vals = [r[col] for r in rows if r.get(col) is not None]
        if len(vals) < 10:
            results[name] = {"status": "insufficient_data"}
            continue
        latest, prev = vals[0], vals[1]
        baseline = vals[1:9]
        mean = statistics.mean(baseline)
        sd = statistics.stdev(baseline) if len(baseline) > 1 else 0.0
        threshold = mean + SETTINGS.trend_z_threshold * sd
        rising = latest > prev and latest > threshold
        results[name] = {
            "latest_pct": latest,
            "prev_pct": prev,
            "trailing_8wk_mean": round(mean, 2),
            "threshold_mean_plus_1_5sd": round(threshold, 2),
            "above_baseline_and_rising": rising,
        }
        if rising:
            escalate_reasons.append(f"Regional HSA {name.upper()} ED visits ({latest}%) exceed 8-week baseline+1.5SD ({threshold:.2f}%).")

    return {
        "scale": "multi_county_hsa_regional (never neighborhood-level)",
        "usable_weeks": len(rows),
        "viruses": results,
        "escalate": bool(escalate_reasons),
        "escalation_reasons": escalate_reasons,
        "usage_rule": "Affects Saturday timing and poster lead-ins only; never tract ranking.",
    }


VIRUS_COLUMNS = {
    "covid": ("COVID", "percent_visits_covid"),
    "influenza": ("Flu", "percent_visits_influenza"),
    "rsv": ("RSV", "percent_visits_rsv"),
}
SEASON_HIGH = 1.3   # month runs 30%+ above the virus's yearly average
SEASON_LOW = 0.8


def _parse_week(v: Any) -> date | None:
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def seasonal_outlook(month: str, county_fips: str | None = None) -> dict[str, Any]:
    """What past years of regional ER data say about this calendar month.

    Compares each virus's average share of ER visits in the target calendar month
    with its average across the year, over every year in disease_weekly. Regional
    (multi-county HSA) data: shapes timing and messaging, never which tracts are picked.
    """
    dates = saturdays_in_month(month)
    target = date.fromisoformat(dates[0])
    rows = [(d, r) for r in fetch_disease_weekly(county_fips) if (d := _parse_week(r.get("week_end")))]
    years = sorted({d.year for d, _ in rows})
    base = {
        "month": month,
        "month_name": target.strftime("%B"),
        "scale": "multi_county_hsa_regional (timing & messaging only, never tract ranking)",
        "years_of_history": len(years),
    }
    if len(rows) < 52:
        return {**base, "status": "insufficient_history", "respiratory_season": False, "viruses": {},
                "summary": "Not enough past years of regional ER data to describe this month's usual pattern."}

    viruses: dict[str, Any] = {}
    for key, (label, col) in VIRUS_COLUMNS.items():
        vals = [(d, r[col]) for d, r in rows if r.get(col) is not None]
        if len(vals) < 52:
            viruses[key] = {"label": label, "status": "insufficient_data"}
            continue
        year_avg = statistics.mean(v for _, v in vals)
        by_month: dict[int, list[float]] = {}
        for d, v in vals:
            by_month.setdefault(d.month, []).append(v)
        month_avgs = {m: statistics.mean(v) for m, v in by_month.items()}
        this = month_avgs.get(target.month)
        if this is None or year_avg <= 0:
            viruses[key] = {"label": label, "status": "insufficient_data"}
            continue
        index = round(this / year_avg, 2)
        peak = max(month_avgs, key=month_avgs.get)
        viruses[key] = {
            "label": label,
            "month_avg_pct": round(this, 2),
            "year_avg_pct": round(year_avg, 2),
            "seasonal_index": index,
            "level": "high" if index >= SEASON_HIGH else "low" if index <= SEASON_LOW else "typical",
            "peak_month": date(2000, peak, 1).strftime("%B"),
        }

    high = [v["label"] for v in viruses.values() if v.get("level") == "high"]

    # Historical respiratory load for each Saturday of the month (same week of the year, all years).
    norms = {k: v["year_avg_pct"] for k, v in viruses.items() if v.get("year_avg_pct")}
    sat_index: dict[str, float] = {}
    for ds in dates:
        sd = date.fromisoformat(ds)
        near = [
            r for d, r in rows
            if abs((d - date(d.year, sd.month, min(sd.day, 28))).days) <= 3
        ]
        scores = []
        for r in near:
            parts = [r[VIRUS_COLUMNS[k][1]] / n for k, n in norms.items() if r.get(VIRUS_COLUMNS[k][1]) is not None]
            if parts:
                scores.append(sum(parts) / len(parts))
        if scores:
            sat_index[ds] = round(statistics.mean(scores), 2)

    focus: list[str] = []
    if "Flu" in high:
        focus.append("Lead outreach with flu: share where to get a flu shot and flu warning signs.")
    if "RSV" in high:
        focus.append("Mention RSV for older adults and families with babies; set up seniors-first seating.")
    if "COVID" in high:
        focus.append("Bring masks and COVID test information; offer an outdoor waiting area.")
    if high:
        focus.append("Prioritize asthma and COPD checks alongside blood pressure and blood sugar.")

    if high:
        summary = (
            f"{target.strftime('%B')} is usually a busy month for {high[0] if len(high) == 1 else ', '.join(high[:-1]) + ' and ' + high[-1]} in this region "
            f"(based on {len(years)} years of ER data). The van still goes to the same neighborhoods; "
            "this changes the order of Saturdays, what the flyers lead with, and what the team preps."
        )
    else:
        summary = (
            f"{target.strftime('%B')} is usually a quieter month for respiratory illness in this region "
            f"(based on {len(years)} years of ER data), so the focus stays on blood pressure and blood sugar."
        )

    return {
        **base,
        "status": "ok",
        "viruses": viruses,
        "respiratory_season": bool(high),
        "high_viruses": high,
        "saturday_respiratory_index": sat_index,
        "screening_focus": focus,
        "summary": summary,
    }


def apply_field_input(
    geo_id: str,
    note_text: str,
    rule_type: str,
    target_date: str | None = None,
    confirmed: bool = False,
) -> dict[str, Any]:
    """Evaluate or apply a human field note with the low-turnout language safeguard.

    rule_type: 'logistics' | 'low_turnout' | 'exclude' | 'penalize' change the plans;
    'spanish_materials' | 'materials_note' only change the posters and van briefs.
    Nothing modifies the plan unless confirmed=True.
    """
    tracts = {t["geo_id"]: t for t in score_tracts()["tracts"]}
    tract = tracts.get(geo_id.zfill(11), {})
    lim_eng = tract.get("pct_limited_english") or 0.0
    no_net = tract.get("pct_no_internet") or 0.0

    safeguard_warning = None
    effective_rule = rule_type
    if rule_type == "low_turnout" and (lim_eng >= SETTINGS.limited_english_pivot_pct or no_net >= SETTINGS.no_internet_paper_pct):
        safeguard_warning = (
            f"Safeguard triggered: Tract {geo_id} has {lim_eng}% limited English and {no_net}% no-internet households. "
            "Low turnout may reflect outreach language/channel mismatch rather than low need. "
            "Recommend keeping the tract and switching to bilingual paper/in-person outreach instead of penalizing."
        )
        effective_rule = "outreach_pivot_recommended"

    restatement = {
        "geo_id": geo_id.zfill(11),
        "neighborhood": tract.get("neighborhood", geo_id),
        "note_text": note_text,
        "requested_rule": rule_type,
        "effective_rule": effective_rule,
        "date": target_date,
        "safeguard_warning": safeguard_warning,
        "confirmed": confirmed,
    }
    if not confirmed:
        restatement["prompt_to_user"] = (
            f"I understood: '{note_text}' for {restatement['neighborhood']} ({effective_rule}). "
            + (f"{safeguard_warning} " if safeguard_warning else "")
            + "Add this to the decision?"
        )
    return restatement


AUDIT_GROUPS = {"white_pop": "White", "black_pop": "Black", "hispanic_pop": "Hispanic or Latino", "asian_pop": "Asian"}


def _group_shares(rows: list[dict[str, Any]]) -> tuple[int, dict[str, float]]:
    total = sum(r.get("total_pop", 0) or 0 for r in rows)
    return total, {g: (sum(r.get(g, 0) or 0 for r in rows) / total if total else 0.0) for g in AUDIT_GROUPS}


def equity_audit(plan_stops: list[dict[str, Any]], county_fips: str | None = None,
                 need_baseline_geo_ids: list[str] | None = None) -> dict[str, Any]:
    """AUDITOR ONLY: did the plan land where the need is, or on a proxy for something else?

    Joins the chosen neighborhoods to ACS demographics (which the planner never sees) and compares
    the mix of residents with the mix in the county's highest-need neighborhoods. A need-targeting
    plan is expected to differ from the county as a whole, so that comparison is reported as
    context, not as a failure. Report-only: the result never changes the plan.
    """
    fips = county_fips or SETTINGS.county_fips
    acs_map = {r["geo_id"]: r for r in fetch_acs_demographics(fips)}

    if need_baseline_geo_ids is None:
        tracts = score_tracts(fips)["tracts"]
        n = max(len(plan_stops) * 2, round(len(tracts) * SETTINGS.audit_need_baseline_share))
        need_baseline_geo_ids = [t["geo_id"] for t in sorted(tracts, key=lambda t: t.get("need_score") or 0, reverse=True)[:n]]

    plan_tot, plan_sh = _group_shares([acs_map[s["geo_id"]] for s in plan_stops if s["geo_id"] in acs_map])
    need_tot, need_sh = _group_shares([acs_map[g] for g in need_baseline_geo_ids if g in acs_map])
    county_tot, county_sh = _group_shares(list(acs_map.values()))

    if not plan_tot or not need_tot:
        return {
            "scale": "census_tract (ACS 5-year Public Domain, Auditor-only)",
            "status": "no_data", "audit_passed": True, "disparity_flags": [], "group_comparison": {},
            "verdict": "Census demographic data was not available for these neighborhoods, so the check could not run.",
        }

    tol = SETTINGS.audit_tolerance_pts
    comparison, flags = {}, []
    for g, label in AUDIT_GROUPS.items():
        p_pct, n_pct, c_pct = plan_sh[g] * 100, need_sh[g] * 100, county_sh[g] * 100
        gap = p_pct - n_pct
        flagged = abs(gap) > tol and max(p_pct, n_pct) >= 5.0
        comparison[g] = {
            "label": label,
            "plan_share_pct": round(p_pct, 1),
            "need_share_pct": round(n_pct, 1),
            "county_share_pct": round(c_pct, 1),
            "gap_vs_need_pts": round(gap, 1),
            "flagged": flagged,
        }
        if flagged:
            flags.append(
                f"{label} residents are {p_pct:.1f}% of people near the stops but {n_pct:.1f}% of people in the county's "
                f"highest-need neighborhoods ({'+' if gap > 0 else ''}{gap:.1f} points, beyond the {tol:g}-point tolerance)."
            )

    # Plain-language context on how need itself is distributed compared with the county.
    higher = [c["label"] for c in comparison.values() if c["need_share_pct"] - c["county_share_pct"] >= 5]
    lower = [c["label"] for c in comparison.values() if c["county_share_pct"] - c["need_share_pct"] >= 5]
    if higher or lower:
        parts = []
        if higher:
            parts.append(f"more {' and '.join(higher)}")
        if lower:
            parts.append(f"less {' and '.join(lower)}")
        context = (f"Need in this county is concentrated in neighborhoods that are {' and '.join(parts)} than the county overall, "
                   "so a plan that follows need will be too. That difference reflects where need is, not a choice to target any group.")
    else:
        context = "The county's highest-need neighborhoods have a similar mix of residents to the county overall."

    passed = not flags
    return {
        "scale": "census_tract (ACS 5-year Public Domain, Auditor-only)",
        "status": "ok",
        "baseline": f"the county's {len(need_baseline_geo_ids)} highest-need neighborhoods",
        "baseline_size": len(need_baseline_geo_ids),
        "tolerance_pts": tol,
        "plan_total_population": plan_tot,
        "group_comparison": comparison,
        "disparity_flags": flags,
        "audit_passed": passed,
        "verdict": ("The plan follows where need is: the mix of people near the stops matches the county's highest-need "
                    f"neighborhoods within {tol:g} percentage points for every group."
                    if passed else
                    "Worth a look: the mix of people near the stops differs from where need is concentrated in the county."),
        "county_context": context,
    }


def nearby_referrals(geo_id: str, limit: int = 3) -> dict[str, Any]:
    """Return the nearest federally recognized safety-net care sites for a tract."""
    tracts = {t["geo_id"]: t for t in fetch_tract_burden()}
    tract = tracts.get(geo_id.zfill(11))
    if not tract or tract.get("centroid_lat") is None:
        return {"geo_id": geo_id, "referrals": []}

    sites = _safety_net_sites(fetch_care_sites_state())
    ranked = []
    for s in sites:
        km = _haversine_km(tract["centroid_lat"], tract["centroid_lon"], s["lat"], s["lon"])
        ranked.append({**s, "straight_line_km": round(km, 2)})
    ranked.sort(key=lambda x: x["straight_line_km"])
    return {
        "geo_id": geo_id.zfill(11),
        "scale": "facility_point (straight-line upper bound; includes care_sites_state)",
        "referrals": ranked[:limit],
    }


def stop_operational_profile(tract: dict[str, Any]) -> dict[str, Any]:
    """Deterministically derive language, outreach channel, senior prep, and top screenings."""
    lim_eng = tract.get("pct_limited_english") or 0.0
    no_net = tract.get("pct_no_internet") or 0.0
    age_65 = tract.get("pct_age_65_plus") or 0.0
    mob = tract.get("pct_mobility_difficulty") or 0.0

    languages = ["English", "Spanish"] if lim_eng >= SETTINGS.limited_english_pivot_pct else ["English (Spanish backup recommended)"]
    channel = (
        "Paper flyers, community partner tables, and in-person canvassing (low internet access)"
        if no_net >= SETTINGS.no_internet_paper_pct
        else "Bilingual SMS/social + local partner flyers"
    )
    accessibility = (
        "Senior-priority setup: seating, shade, step-stool/wheelchair clearance"
        if (age_65 >= 14.0 or mob >= 18.0)
        else "Standard mobile screening setup"
    )
    conditions = sorted(
        [
            ("High Blood Pressure", tract.get("pct_high_bp") or 0.0),
            ("Diabetes", tract.get("pct_diabetes") or 0.0),
            ("Asthma", tract.get("pct_asthma") or 0.0),
            ("COPD", tract.get("pct_copd") or 0.0),
        ],
        key=lambda x: x[1],
        reverse=True,
    )
    unins = tract.get("pct_uninsured") or 0.0
    diab = tract.get("pct_diabetes") or 0.0
    bp = tract.get("pct_high_bp") or 0.0
    chk = tract.get("pct_checkup")
    missed = round(100.0 - chk, 1) if chk is not None else 0.0
    asthma = tract.get("pct_asthma") or 0.0
    copd = tract.get("pct_copd") or 0.0

    # Shift timing within the van's Saturday schedule.
    if age_65 >= 18.0:
        shift = f"Early Saturday (about 9am-1pm) with Medicare navigation: {age_65:.1f}% of residents are 65+."
    elif unins >= 15.0:
        shift = (f"Saturday late morning to afternoon (about 10am-4pm) with an ACA/Medicaid enrollment "
                 f"navigator: {unins:.1f}% of working-age adults are uninsured.")
    else:
        shift = "Saturday daytime (about 9am-3pm) with sliding-scale clinic navigation."

    # Preventive screening kit only: no individual triage or prescribing.
    loadout: list[str] = []
    if diab >= 11.0 or bp >= 32.0 or missed >= 25.0:
        loadout.append(f"Chronic-disease kit: blood pressure cuffs, A1C/glucose finger-sticks, primary-care referral cards "
                       f"(diabetes {diab:.1f}%, high blood pressure {bp:.1f}%, no checkup last year {missed:.1f}%).")
    if asthma >= 10.0 or copd >= 6.5:
        loadout.append(f"Breathing kit: asthma education, inhaler-spacer checks, peak-flow meter "
                       f"(asthma {asthma:.1f}%, COPD {copd:.1f}%).")
    if mob >= 14.0 or age_65 >= 18.0:
        loadout.append(f"Accessibility: wheelchair ramp, seated intake, local ride coordination (mobility difficulty {mob:.1f}%).")
    if not loadout:
        loadout.append("General screening kit: blood pressure, glucose/A1C, and safety-net clinic referral cards.")

    return {
        "languages": languages,
        "recommended_channel": channel,
        "accessibility_setup": accessibility,
        "top_modeled_conditions": [{"condition": c, "modeled_pct": v} for c, v in conditions[:3]],
        "recommended_shift": shift,
        "clinical_loadout": loadout,
    }


def exposure_summary(county_fips: str | None = None) -> dict[str, Any]:
    """Summarize PM2.5 exposure at its true 12 km modeling grid resolution."""
    rows = fetch_exposure_tracts(county_fips)
    means = sorted(r["pm25_mean"] for r in rows if r.get("pm25_mean") is not None)
    if not means:
        return {"scale": "12km_modeling_grid", "status": "no_data"}
    p10 = means[max(0, int(0.10 * (len(means) - 1)))]
    p90 = means[min(len(means) - 1, int(0.90 * (len(means) - 1)))]
    spread = round(p90 / p10, 2) if p10 > 0 else None
    avg_days_12 = round(statistics.mean(r.get("days_over_12") or 0 for r in rows), 1)
    avg_days_20 = round(statistics.mean(r.get("days_over_20") or 0 for r in rows), 1)
    return {
        "scale": "12km_modeling_grid (cannot separate adjacent neighborhoods)",
        "county_pm25_p10": p10,
        "county_pm25_p90": p90,
        "p90_to_p10_ratio": spread,
        "avg_days_over_12_ugm3": avg_days_12,
        "avg_days_over_20_ugm3": avg_days_20,
        "usage_rule": "County-level bad-air context only; never used to rank neighborhoods.",
    }
