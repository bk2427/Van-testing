"""Budget & cost justification for an approved van plan.

An ESTIMATE, not an expense report: nothing has been spent yet. Every default rate is a
public-domain US government figure with its source and retrieval date, and every default the
user should replace with their own number is labelled as an assumption. Cost never feeds the
ranking: one van and four Saturdays cost about the same wherever the van parks.
"""

from __future__ import annotations

import csv
import io
import math
from typing import Any

RETRIEVED = "2026-12-08"

SOURCES = {
    "oews": {
        "name": "BLS Occupational Employment and Wage Statistics, May 2025, Chicago-Naperville-Elgin metro (mean hourly wage)",
        "url": "https://www.bls.gov/oes/",
        "license": "US Government work (public domain)",
    },
    "ecec": {
        "name": "BLS Employer Costs for Employee Compensation, Q2 2026, state and local government: benefits are 38.8% of total compensation, wages 61.2%",
        "url": "https://www.bls.gov/ecec/",
        "license": "US Government work (public domain)",
    },
    "irs": {
        "name": "IRS Notice 2026-10: 2026 business standard mileage rate, 72.5 cents per mile (covers fuel, maintenance, insurance and depreciation)",
        "url": "https://www.irs.gov/newsroom/irs-sets-2026-business-standard-mileage-rate-at-725-cents-per-mile-up-25-cents",
        "license": "US Government work (public domain)",
    },
    "mobile_clinics": {
        "name": "Analysis of Annual Costs of Mobile Clinics in the Southern United States (J Prim Care Community Health, 2020): 96 programs, cost per patient visit $65 to $529",
        "url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC7758644",
        "license": "Cited as a published benchmark; no data loaded",
    },
    "ahrq_ed": {
        "name": "AHRQ HCUP Statistical Brief #268: average cost of an emergency department visit, 2017, $530",
        "url": "https://hcup-us.ahrq.gov/reports/statbriefs/sb268-ED-Costs-2017.jsp",
        "license": "US Government work (public domain)",
    },
}

# role: (label, mean hourly wage, BLS occupation code)
WAGES = {
    "rn": ("Registered nurse", 47.08, "29-1141"),
    "np": ("Nurse practitioner", 63.96, "29-1171"),
    "ma": ("Medical assistant", 22.63, "31-9092"),
    "chw": ("Community health worker", 25.70, "21-1094"),
    "driver": ("Van driver (light truck driver)", 26.34, "53-3033"),
}

BENEFITS_SHARE = 0.388  # of total compensation, state & local government (ECEC)
BENEFITS_MARKUP = round(BENEFITS_SHARE / (1 - BENEFITS_SHARE), 3)  # 0.634 on top of wages
IRS_MILEAGE = 0.725
ROAD_FACTOR = 1.3  # straight-line to road miles; an assumption, stated as one
KM_PER_MILE = 1.609344

DEFAULT_ASSUMPTIONS: dict[str, Any] = {
    "crew": {"rn": 1, "np": 0, "ma": 1, "chw": 1, "driver": 1},
    "open_hours": 4.0,           # e.g. 10am-2pm
    "setup_travel_hours": 2.0,   # loading, driving, setup and pack-down
    "supplies_per_person": 6.0,  # glucose strip, lancet, cuff covers, gloves, wipes
    "fixed_per_saturday": 150.0, # canopy/table rental, generator fuel, water, signage
    "print_per_page": 0.50,      # colour letter-size poster
    "copies_per_poster": 25,     # copies of each poster page to put up
    "turnout": {"low": 20, "likely": 35, "high": 50},
    "miles": {},                 # geo_id -> round-trip miles, overrides the estimate
}

ASSUMPTION_NOTES = {
    "open_hours": "Assumption: a 4-hour Saturday clinic. Change it to your real hours.",
    "setup_travel_hours": "Assumption: 2 paid hours for loading, driving, setup and pack-down.",
    "supplies_per_person": "Assumption: about $6 of consumables per person screened (glucose strip, lancet, gloves, wipes). No clean public price source exists; use your purchasing figure.",
    "fixed_per_saturday": "Assumption: $150 per Saturday for canopy/table, generator fuel, water and signage.",
    "print_per_page": "Assumption: $0.50 per colour letter-size page.",
    "turnout": "Assumption: we have no past turnout data, so the report shows a range. The field-report agent would replace these with real counts.",
    "miles": "Estimated as straight-line distance from the depot x 1.3 for roads, there and back. Type the real round-trip miles if you know them.",
}


def _merge(assumptions: dict[str, Any] | None) -> dict[str, Any]:
    a = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULT_ASSUMPTIONS.items()}
    for k, v in (assumptions or {}).items():
        if k not in a or v is None:
            continue
        if isinstance(a[k], dict) and isinstance(v, dict):
            a[k].update({kk: vv for kk, vv in v.items() if vv not in (None, "")})
        else:
            a[k] = v
    for k in ("open_hours", "setup_travel_hours", "supplies_per_person", "fixed_per_saturday", "print_per_page"):
        a[k] = max(0.0, float(a[k]))
    a["copies_per_poster"] = max(0, int(a["copies_per_poster"]))
    a["crew"] = {r: max(0, int(a["crew"].get(r, 0) or 0)) for r in WAGES}
    t = sorted(max(1, int(a["turnout"].get(k, 1) or 1)) for k in ("low", "likely", "high"))
    a["turnout"] = dict(zip(("low", "likely", "high"), t))
    a["miles"] = {g: max(0.0, float(m)) for g, m in a["miles"].items()}
    return a


def depot_from_tracts(tracts: list[dict[str, Any]]) -> dict[str, Any]:
    """Default depot: the centre of the county's tracts. Replace with real miles when known."""
    pts = [(t["centroid_lat"], t["centroid_lon"]) for t in tracts
           if t.get("centroid_lat") is not None and t.get("centroid_lon") is not None]
    if not pts:
        return {"lat": None, "lon": None, "label": "unknown depot"}
    return {"lat": sum(p[0] for p in pts) / len(pts), "lon": sum(p[1] for p in pts) / len(pts),
            "label": "centre of the county's census tracts"}


def _round_trip_miles(stop: dict[str, Any], depot: dict[str, Any]) -> float | None:
    if depot.get("lat") is None or stop.get("centroid_lat") is None:
        return None
    lat1, lon1, lat2, lon2 = map(math.radians, (depot["lat"], depot["lon"], stop["centroid_lat"], stop["centroid_lon"]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    km = 2 * 6371.0 * math.asin(math.sqrt(h))
    return round(2 * ROAD_FACTOR * km / KM_PER_MILE, 1)


def _plan_cost(stops: list[dict[str, Any]], a: dict[str, Any], depot: dict[str, Any],
               poster_pages_count: int) -> dict[str, Any]:
    paid_hours = a["open_hours"] + a["setup_travel_hours"]
    crew_lines = []
    staff_per_sat = 0.0
    for role, n in a["crew"].items():
        if not n:
            continue
        label, wage, code = WAGES[role]
        loaded = wage * (1 + BENEFITS_MARKUP)
        cost = n * paid_hours * loaded
        staff_per_sat += cost
        crew_lines.append({"role": label, "count": n, "bls_code": code, "hourly_wage": wage,
                           "loaded_hourly": round(loaded, 2), "per_saturday": round(cost, 2)})

    per_stop = []
    for s in stops:
        est = _round_trip_miles(s, depot)
        miles = a["miles"].get(s["geo_id"], est)
        mileage = (miles or 0.0) * IRS_MILEAGE
        fixed = staff_per_sat + mileage + a["fixed_per_saturday"]
        per_stop.append({
            "geo_id": s["geo_id"], "date": s["date"], "place": s["neighborhood"],
            "round_trip_miles": miles, "miles_estimated": s["geo_id"] not in a["miles"],
            "staff": round(staff_per_sat, 2), "mileage": round(mileage, 2),
            "fixed": round(a["fixed_per_saturday"], 2),
            "supplies": {k: round(v * a["supplies_per_person"], 2) for k, v in a["turnout"].items()},
            "total": {k: round(fixed + v * a["supplies_per_person"], 2) for k, v in a["turnout"].items()},
            "uninsured_nearby": s.get("est_uninsured_pop"),
            "residents": s.get("svi_total_pop"),
        })

    printing = poster_pages_count * a["copies_per_poster"] * a["print_per_page"]
    month = {k: round(sum(p["total"][k] for p in per_stop) + printing, 2) for k in ("low", "likely", "high")}
    people = {k: v * len(per_stop) for k, v in a["turnout"].items()}
    return {
        "crew": crew_lines, "paid_hours": paid_hours, "staff_per_saturday": round(staff_per_sat, 2),
        "per_stop": per_stop, "printing": round(printing, 2), "month_total": month,
        "people_screened": people,
        # Fewer people -> higher cost per person, so the "low turnout" case is the expensive one.
        "cost_per_person": {k: round(month[k] / people[k], 2) for k in month},
    }


def compute_budget(approved: dict[str, Any], plan: dict[str, Any], depot: dict[str, Any],
                   poster_pages_count: int, assumptions: dict[str, Any] | None = None) -> dict[str, Any]:
    a = _merge(assumptions)
    key = approved["selected_plan_key"]
    other_key = "plan_b_reach_weighted" if key == "plan_a_severity_first" else "plan_a_severity_first"
    chosen = _plan_cost(approved["selected_plan"]["stops"], a, depot, poster_pages_count)

    comparison = {}
    for k in (key, other_key):
        p = plan.get(k) or {}
        cost = chosen if k == key else _plan_cost(p.get("stops", []), a, depot, poster_pages_count)
        people = (p.get("need_profile") or {}).get("_people") or {}
        unins = people.get("uninsured_adults") or 0
        comparison[k] = {
            "label": "Plan A (highest need first)" if k == "plan_a_severity_first" else "Plan B (reach more people)",
            "chosen": k == key,
            "month_likely": cost["month_total"]["likely"],
            "uninsured_adults_nearby": unins,
            "residents_nearby": people.get("residents"),
            "seniors_nearby": people.get("seniors_65_plus"),
            "avg_need_score": round(sum(s.get("need_score", 0) for s in p.get("stops", [])) / max(1, len(p.get("stops", []))), 3),
        }

    return {
        "status": "estimate",
        "month_name": approved.get("month_name"),
        "plan_label": comparison[key]["label"],
        "assumptions": a,
        "assumption_notes": ASSUMPTION_NOTES,
        "rates": {
            "wages": {r: {"label": w[0], "hourly": w[1], "bls_code": w[2]} for r, w in WAGES.items()},
            "benefits_markup": BENEFITS_MARKUP,
            "irs_mileage": IRS_MILEAGE,
            "road_factor": ROAD_FACTOR,
        },
        "depot": depot,
        "chosen": chosen,
        "comparison": comparison,
        "benchmarks": {"mobile_clinic_per_visit": [65, 529], "ed_visit_2017": 530},
        "sources": SOURCES,
        "retrieved": RETRIEVED,
    }


def budget_csv(b: dict[str, Any]) -> str:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Budget estimate", b["plan_label"], b["month_name"]])
    w.writerow([])
    w.writerow(["Date", "Neighborhood", "Round-trip miles", "Miles estimated", "Staff", "Mileage", "Site & equipment",
                "Supplies (low)", "Supplies (likely)", "Supplies (high)", "Total (low)", "Total (likely)", "Total (high)"])
    for p in b["chosen"]["per_stop"]:
        w.writerow([p["date"], p["place"], p["round_trip_miles"], "yes" if p["miles_estimated"] else "no",
                    p["staff"], p["mileage"], p["fixed"], *p["supplies"].values(), *p["total"].values()])
    c = b["chosen"]
    w.writerow(["", "Posters", "", "", "", "", "", "", "", "", c["printing"], c["printing"], c["printing"]])
    w.writerow(["", "Month total", "", "", "", "", "", "", "", "", *c["month_total"].values()])
    w.writerow(["", "Cost per person screened", "", "", "", "", "", "", "", "", *c["cost_per_person"].values()])
    w.writerow([])
    w.writerow(["Role", "People", "BLS code", "Hourly wage", "With benefits", "Per Saturday"])
    for r in c["crew"]:
        w.writerow([r["role"], r["count"], r["bls_code"], r["hourly_wage"], r["loaded_hourly"], r["per_saturday"]])
    w.writerow([])
    w.writerow(["Source", "URL", "License"])
    for s in b["sources"].values():
        w.writerow([s["name"], s["url"], s["license"]])
    return out.getvalue()
