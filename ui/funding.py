"""Funding accountability report: did the van go where the need was?

Written for a program director answering a funder. Three kinds of evidence:
1. Need concentration: the chosen neighborhoods against the whole county.
2. The convenient alternatives ("where the parking was easy") on the same measures.
3. The independent demographic check of a plan built without demographics, comparing the
   people near the stops with the people in the county's highest-need neighborhoods, so a
   reader can see whether the plan followed need or a proxy for something else. Reported
   whether or not it is comfortable.

Every number is computed here from the plan and the source tables; nothing is written by a
language model. Places are named by neighborhood, never by census tract ID.
"""

from __future__ import annotations

import statistics
from datetime import date
from typing import Any

from agent.tools import equity_audit

# key, label, unit, direction ("high" = higher means more need)
MEASURES = [
    ("need_score", "Need score (0 to 1)", "", "high"),
    ("pct_uninsured", "Adults 18-64 without insurance", "%", "high"),
    ("pct_checkup", "Adults who had a routine checkup", "%", "low"),
    ("km_to_safety_net", "Distance to a clinic that serves uninsured patients", " km", "high"),
    ("pct_no_vehicle", "Households without a car", "%", "high"),
    ("pct_high_bp", "Adults with high blood pressure", "%", "high"),
    ("pct_diabetes", "Adults with diabetes", "%", "high"),
]

SCALE_ROWS = [
    ("Need score, uninsured, checkups, chronic conditions", "Census tract (neighborhood)", "Modeled: CDC PLACES estimates, not patient counts"),
    ("Households without a car, residents", "Census tract", "Measured: Census/ACS via CDC SVI 2022"),
    ("Distance to a clinic", "Facility point to tract centre", "Measured, straight-line: an upper bound; free and county clinics are not in the federal files"),
    ("Demographic check", "Census tract", "Measured: ACS 5-year; used only after the plan was made"),
    ("Seasonal timing", "Several counties (Health Service Area)", "Measured, regional: shapes timing and messaging only, never where"),
    ("Cost estimate", "Per Saturday", "Estimated: cited BLS and IRS rates plus labelled assumptions"),
]


def _mean(rows: list[dict[str, Any]], key: str) -> float | None:
    vals = [r[key] for r in rows if r.get(key) is not None]
    return statistics.mean(vals) if vals else None


def _f(v: float | None, unit: str = "") -> str:
    if v is None:
        return "n/a"
    return f"{v:.2f}" if unit == "" else f"{v:.1f}{unit}"


def _ratio(plan_v: float | None, county_v: float | None) -> str:
    if plan_v is None or not county_v:
        return "n/a"
    return f"{plan_v / county_v:.1f}x"


def _need_lead(rows: list[dict[str, Any]], tracts: list[dict[str, Any]]) -> str:
    """The single clearest sentence on need concentration."""
    n = len(tracts)
    ranks = sorted(r.get("county_rank") or n for r in rows)
    worst = ranks[-1] if ranks else n
    top_pct = max(1, round(100 * worst / n)) if n else 100
    unins_ratio = _ratio(_mean(rows, "pct_uninsured"), _mean(tracts, "pct_uninsured"))
    return (f"All {len(rows)} stops rank in the top {top_pct}% of the county's {n:,} neighborhoods for need "
            f"(ranks {', '.join(f'#{r}' for r in ranks)}), and their uninsured rate is {unins_ratio} the county average.")


def _baselines(tracts: list[dict[str, Any]], k: int) -> dict[str, list[dict[str, Any]]]:
    """Convenient plans a funder worries about: easy to staff and park, not chosen on need."""
    with_dist = [t for t in tracts if t.get("km_to_safety_net") is not None]
    return {
        "Next to an existing clinic": sorted(with_dist, key=lambda t: t["km_to_safety_net"])[:k],
        "Most populous neighborhoods": sorted(tracts, key=lambda t: t.get("svi_total_pop") or 0, reverse=True)[:k],
    }


def funding_report(approved: dict[str, Any], plan: dict[str, Any], tracts: list[dict[str, Any]],
                   county_fips: str, budget: dict[str, Any] | None = None) -> str:
    key = approved["selected_plan_key"]
    other_key = "plan_b_reach_weighted" if key == "plan_a_severity_first" else "plan_a_severity_first"
    label = {"plan_a_severity_first": "Plan A (highest need first)", "plan_b_reach_weighted": "Plan B (reach more people)"}
    stops = approved["selected_plan"]["stops"]
    by_geo = {t["geo_id"]: t for t in tracts}
    rows = [by_geo.get(s["geo_id"], s) for s in stops]
    other_rows = [by_geo.get(s["geo_id"], s) for s in (plan.get(other_key) or {}).get("stops", [])]
    k = len(rows)

    lines = [
        f"# Funding accountability report: {label[key]}, {approved.get('month_name', '')}",
        "",
        "**The question a funder asks:** did the van go where the need was, or where the parking was easy? "
        "This report answers with the plan's own numbers, the convenient alternatives, and an independent check "
        "of a plan that was built without demographics.",
        "",
        "## The short answer",
        f"- **Need:** {_need_lead(rows, tracts)}",
    ]

    # 2. Easy-parking comparison (computed first for the short answer)
    sets = {label[key] + " (approved)": rows, label[other_key]: other_rows, **_baselines(tracts, k)}
    approved_need = _mean(rows, "need_score") or 0
    easy = {n: _mean(r, "need_score") or 0 for n, r in sets.items() if n not in (label[key] + " (approved)", label[other_key])}
    if easy:
        best_easy, best_val = max(easy.items(), key=lambda kv: kv[1])
        lines.append(f"- **Convenience:** the approved plan's average need score is {approved_need:.2f}; the best convenient "
                     f"alternative (\"{best_easy.lower()}\") averages {best_val:.2f}.")

    # 3. Audit
    audit_plan = equity_audit(stops, county_fips)
    if audit_plan.get("group_comparison"):
        lines.append(f"- **Independent check:** {audit_plan['verdict']} It ran after the plan was made and did not change it.")
    if budget:
        c = budget["chosen"]
        lines.append(f"- **Estimated cost:** about ${c['month_total']['likely']:,.0f} for the month "
                     f"(${c['cost_per_person']['high']:,.0f} to ${c['cost_per_person']['low']:,.0f} per person screened, depending on turnout). "
                     "Cost was not used to choose the stops.")

    # 1. Need concentration
    lines += [
        "",
        "## 1. The chosen neighborhoods against the whole county",
        "",
        "| Measure | Chosen stops (average) | County average | Chosen vs county |",
        "|---|---|---|---|",
    ]
    for mkey, mlabel, unit, direction in MEASURES:
        pv, cv = _mean(rows, mkey), _mean(tracts, mkey)
        note = " (lower means more need)" if direction == "low" else ""
        lines.append(f"| {mlabel}{note} | {_f(pv, unit)} | {_f(cv, unit)} | {_ratio(pv, cv)} |")
    lines += [
        "",
        "| Saturday | Neighborhood | County need rank | Uninsured | Distance to safety-net clinic |",
        "|---|---|---|---|---|",
    ]
    for s, r in zip(stops, rows):
        lines.append(f"| {date.fromisoformat(s['date']).strftime('%a, %b %-d')} | {s['neighborhood']} | #{r.get('county_rank', 'n/a')} of {len(tracts):,} "
                     f"| {_f(r.get('pct_uninsured'), '%')} | {_f(r.get('km_to_safety_net'), ' km')} |")

    lines += [
        "",
        "## 2. Where the parking was easy: the convenient alternatives",
        "",
        "The same four Saturdays, spent three other ways. The two convenient plans are what a van tends to do without a method: "
        "park near a clinic that already exists, or where the most people live.",
        "",
        "| Plan | Average need score | Uninsured | Had a checkup | Distance to safety-net clinic | Households without a car |",
        "|---|---|---|---|---|---|",
    ]
    for name, r in sets.items():
        lines.append(f"| {name} | {_f(_mean(r, 'need_score'))} | {_f(_mean(r, 'pct_uninsured'), '%')} | {_f(_mean(r, 'pct_checkup'), '%')} "
                     f"| {_f(_mean(r, 'km_to_safety_net'), ' km')} | {_f(_mean(r, 'pct_no_vehicle'), '%')} |")
    lines += [
        "",
        "A plan parked next to existing clinics reaches people who can already get care: the \"very expensive health fair for "
        "people who already have a doctor\" this program exists to avoid.",
        "",
        "## 3. Who this plan lands on: the independent check",
        "",
        "Race and ethnicity were **never used to choose** where the van goes. After the plan was made, a separate reviewer that the "
        "planner cannot see joined the chosen neighborhoods to Census demographics. It reports; it cannot change the plan.",
        "",
    ]
    if audit_plan.get("group_comparison"):
        tol = audit_plan["tolerance_pts"]
        lines += [
            f"**What it compares.** If the plan follows need, the people near its stops should look like the people in "
            f"{audit_plan['baseline']}. If they look very different, the plan may be picking up a proxy for something other than need. "
            f"A group is flagged when its share near the stops differs from its share of the high-need neighborhoods by more than "
            f"{tol:g} percentage points.",
            "",
            f"**Result: {audit_plan['verdict']}**",
            "",
            "| Group | Near the stops | County's highest-need neighborhoods | Difference | Whole county (context) |",
            "|---|---|---|---|---|",
        ]
        for c in audit_plan["group_comparison"].values():
            gap = c["gap_vs_need_pts"]
            lines.append(f"| {c['label']} | {c['plan_share_pct']:.1f}% | {c['need_share_pct']:.1f}% "
                         f"| {'+' if gap > 0 else ''}{gap:.1f} pts{' (flagged)' if c['flagged'] else ''} | {c['county_share_pct']:.1f}% |")
        lines += ["", f"**Compared with the whole county.** {audit_plan['county_context']}"]
        if audit_plan.get("disparity_flags"):
            lines += ["", "**Flags raised:**"] + [f"- {f}" for f in audit_plan["disparity_flags"]]
            lines.append("- These are reported, not corrected automatically. Moving the van to change these numbers would make race "
                         "a deciding factor, which this program does not do. The outreach lead can change a stop for a need-based reason.")
    else:
        lines.append(audit_plan.get("verdict") or "Census demographic data was not available, so the check could not run. That is reported here rather than skipped.")

    notes = [n for n in approved.get("field_inputs") or [] if not str(n.get("note_text", "")).startswith("Auto-revision")]
    lines += ["", "## 4. Human decisions on the record", ""]
    if notes:
        lines.append("The outreach lead confirmed these changes before approving. Each one is applied the same way to both plans.")
        lines += [f"- {n.get('neighborhood') or n.get('geo_id', '')}: {n.get('note_text', '')}" for n in notes]
    else:
        lines.append("No local changes were made: the approved plan is the one the method produced.")
    lines.append(f"- The outreach lead chose **{label[key]}** over {label[other_key]}. Section 2 shows both.")

    lines += [
        "",
        "## 5. How sure are these numbers?",
        "",
        "| Figure | Level | Measured or modeled |",
        "|---|---|---|",
    ] + [f"| {a} | {b} | {c} |" for a, b, c in SCALE_ROWS]
    g = plan.get("data_guards") or {}
    if g:
        lines += ["", "**Data checks applied before ranking:**"]
        lines.append(f"- {g.get('excluded_low_population_tracts', 0)} tract(s) with fewer than {g.get('min_residents', 250)} residents "
                     "(parks, airports, industrial land) were left out: too few people to serve, and their rates are unstable.")
        if g.get("hpsa_in_access_pillar"):
            lines.append(f"- {g.get('hpsa_designated_tracts', 0)} tract(s) carry a live federal shortage-area (HPSA) designation; "
                         "each tract's own score counts for 20% of the access part of the need score. No designation is not proof of enough providers.")
        else:
            lines.append("- This county has no live federal shortage-area designations, so the access score uses distance alone.")
        lines.append(f"- Distances use the nearest clinic that serves uninsured patients statewide, so {g.get('border_clinic_closer_tracts', 0)} "
                     "tract(s) where a clinic across the county line is closer are not made to look farther than they are.")

    lines += [
        "",
        "## 6. What this report cannot show yet",
        "- **Who actually came.** There is no turnout data yet, so this shows who the plan *targets*, not who it *served*. "
        "Recording headcount, ZIP code of residence and insurance status (aggregate, no names) after each Saturday would close that gap.",
        "- **Health outcomes.** A screening is not a diagnosis or treatment; follow-up referrals are listed in the site briefs.",
    ] + [f"- {t}" for t in approved.get("what_we_could_not_tell_you") or []]

    if budget:
        c = budget["chosen"]
        crew_text = ", ".join(f"{r['count']} {r['role'].lower()}" for r in c["crew"])
        lines += [
            "",
            "## Appendix: estimated cost",
            "",
            "**An estimate, not an expense report.** Rates are cited BLS (wages, benefits) and IRS (mileage) figures; turnout, "
            "supplies and site costs are labelled assumptions you can change in the app.",
            "",
            "| | Low turnout | Likely | High turnout |",
            "|---|---|---|---|",
            f"| People screened per Saturday | {budget['assumptions']['turnout']['low']} | {budget['assumptions']['turnout']['likely']} | {budget['assumptions']['turnout']['high']} |",
            f"| Month total | ${c['month_total']['low']:,.0f} | ${c['month_total']['likely']:,.0f} | ${c['month_total']['high']:,.0f} |",
            f"| Cost per person screened | ${c['cost_per_person']['low']:,.0f} | ${c['cost_per_person']['likely']:,.0f} | ${c['cost_per_person']['high']:,.0f} |",
            "",
            f"Staff ${c['staff_per_saturday']:,.0f} per Saturday ({crew_text}, "
            f"{c['paid_hours']:g} paid hours each); posters ${c['printing']:,.0f}. "
            "Published mobile clinic programs run $65 to $529 per visit; that is a benchmark, not a savings claim. "
            "The line-by-line budget downloads as a spreadsheet.",
            "",
            "**Sources:** " + "; ".join(f"{s['name']} ({s['url']})" for s in budget["sources"].values()),
        ]
    return "\n".join(lines)
