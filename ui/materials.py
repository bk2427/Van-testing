"""The three documents produced when a plan is approved.

1. Selection analysis: the case for the chosen plan, for directors, funders and
   community members who ask "why there and not here?". Includes every change the
   outreach lead confirmed in chat.
2. Posters and messages (English / Spanish): ready-to-fill flyer and SMS copy per stop.
3. Van site briefs: what the nurse practitioner and driver need for each Saturday.

Every number comes from the approved plan payload; nothing is computed by a language model.
Places are named by neighborhood or suburb and ZIP code, never by census tract ID.
"""

from __future__ import annotations

from datetime import date
from typing import Any

RULE_WORDS = {
    "low_turnout": "Lowered its priority (low turnout reported)",
    "penalize": "Lowered its priority",
    "exclude": "Removed from both plans",
    "logistics": "Blocked that Saturday",
    "outreach_pivot_recommended": "Kept it, and switched to bilingual paper and in-person outreach (safeguard: low turnout may reflect a language or internet barrier)",
    "spanish_materials": "Spanish posters and bilingual messages added (materials only)",
    "materials_note": "Added to the posters and van brief (materials only)",
}

MATERIAL_RULES = {"spanish_materials", "materials_note"}


def _stop_notes(approved: dict[str, Any], geo_id: str, rule: str) -> list[dict[str, Any]]:
    return [n for n in approved.get("field_inputs") or [] if n.get("geo_id") == geo_id and n.get("rule_type") == rule]


def _spanish_requested(approved: dict[str, Any], geo_id: str) -> bool:
    return bool(_stop_notes(approved, geo_id, "spanish_materials"))

WEIGHTS_TEXT = (
    "Unmet care need (40%): uninsured adults, missed checkups, high blood pressure, diabetes, asthma, COPD. "
    "Distance to care (35%): straight-line distance to the nearest clinic that serves uninsured patients, "
    "and how much farther that is than the nearest clinic of any kind. "
    "Transportation barriers (25%): households without a car, adults who report lacking transportation, "
    "and adults with mobility difficulty."
)


def _d(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%A, %B %-d")


def _d_es(iso: str) -> str:
    d = date.fromisoformat(iso)
    meses = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
             "septiembre", "octubre", "noviembre", "diciembre"]
    return f"sábado {d.day} de {meses[d.month - 1]}"


def _fmt(v: Any, unit: str = "") -> str:
    if v is None:
        return "n/a"
    if isinstance(v, float):
        return f"{v:,.1f}{unit}" if abs(v) >= 10 or unit.strip() == "km" else f"{v}{unit}"
    if isinstance(v, int):
        return f"{v:,}{unit}"
    return f"{v}{unit}"


def _human_notes(field_inputs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [n for n in field_inputs or [] if not str(n.get("note_text", "")).startswith("Auto-revision")]


def selection_analysis(approved: dict[str, Any], plan: dict[str, Any]) -> str:
    chosen = approved["selected_plan"]
    key = approved["selected_plan_key"]
    other_key = "plan_b_reach_weighted" if key == "plan_a_severity_first" else "plan_a_severity_first"
    other = plan.get(other_key, {})
    letter, other_letter = ("A", "B") if key == "plan_a_severity_first" else ("B", "A")
    stops = chosen["stops"]
    total = plan.get("tract_count")
    seasonal = plan.get("seasonal") or {}
    profile = chosen.get("need_profile") or {}
    people = profile.get("_people", {})

    out: list[str] = []
    out.append(f"# Selection analysis: {approved['month_name']} mobile screening plan")
    out.append(f"**Approved:** Plan {letter}, {chosen.get('short_name', '')}. {chosen.get('summary', '')}")

    out.append("## 1. The decision in brief")
    out.append(
        f"Out of {total:,} neighborhoods (census tracts) in the county, the van will visit these {len(stops)}. "
        f"Together they are home to about {people.get('residents', 0):,} people, including roughly "
        f"{chosen.get('total_est_uninsured_reached', 0):,} uninsured adults and {people.get('seniors_65_plus', 0):,} residents 65 and older. "
        f"On average they rank in the top {_top_share(stops, total)} of the county for need."
    )
    if seasonal.get("summary"):
        out.append(seasonal["summary"])

    out.append("## 2. The schedule")
    for s in stops:
        out.append(f"### {_d(s['date'])}: {s['neighborhood']}")
        out.append(f"- **Need rank:** #{s.get('county_rank')} of {total:,} (need score {s['need_score']} on a 0-1 scale)")
        out.append(
            f"- **Key facts:** {_fmt(s.get('pct_uninsured'), '%')} of adults 18-64 uninsured; "
            f"{_fmt(s.get('km_to_safety_net'), ' km')} to the nearest clinic that serves uninsured patients; "
            f"{_fmt(s.get('pct_no_vehicle'), '%')} of households without a car"
        )
        out.append("- **Why here:** " + "; ".join(r.rstrip(".") for r in s.get("why_selected", [])) + ".")
        if s.get("timing_note"):
            out.append(f"- **Why this Saturday:** {s['timing_note']}")

    out.append("## 3. How these neighborhoods compare with the county")
    table = ["| Measure | These stops (avg) | County (avg) | |", "|---|---|---|---|"]
    for k, v in profile.items():
        if k.startswith("_") or v.get("avg") is None:
            continue
        flag = "more need" if v.get("more_need_than_county") else ""
        table.append(f"| {v['label']} | {_fmt(v['avg'], v['unit'])} | {_fmt(v.get('county_avg'), v['unit'])} | {flag} |")
    out.append("\n".join(table))

    out.append(f"## 4. Why not other neighborhoods?")
    out.append(
        f"Plan {other_letter} ({other.get('short_name', '')}) was the alternative. "
        + (plan.get("comparison", {}).get("summary") or "")
    )
    runners = approved.get("runners_up") or []
    if runners:
        out.append("The next neighborhoods in line, and why they were not chosen this month:")
        for r in runners:
            out.append(f"- **{r['neighborhood']}** (need score {r['need_score']}): {r['why_not_selected']}")
    ties = plan.get("ties_detected") or []
    if ties:
        out.append(
            "**Close calls:** "
            + "; ".join(f"{t['name_b']} scored within {t['score_diff']} of {t['name_a']}" for t in ties)
            + ". These differences are inside the data's margin of error, so local knowledge should break the tie."
        )

    out.append("## 5. What the outreach lead added")
    notes = _human_notes(approved.get("field_inputs"))
    if notes:
        out.append("These changes were discussed and confirmed before approval. Plan changes rebuilt both plans; "
                   "materials-only requests changed the posters and van briefs, not where the van goes:")
        for n in notes:
            when = f" ({_d(n['date'])})" if n.get("date") else ""
            out.append(f"- **{n.get('neighborhood') or n['geo_id']}{when}:** \"{n.get('note_text', '')}\" → {RULE_WORDS.get(n.get('rule_type'), n.get('rule_type'))}")
    else:
        out.append("No field changes were made; this is the plan as the data ranked it.")

    out.append("## 6. How the decision was made and checked")
    out.append(f"**Need score.** {WEIGHTS_TEXT} Each measure is ranked across the county so no single one dominates.")
    out.append(
        f"**Spacing.** Stops are at least {plan.get('min_spacing_km')} km apart so the van does not serve the same area twice in a month."
    )
    out.append(
        "**Seasonal timing.** Past years of regional ER data decide what each Saturday leads with and, in respiratory season, "
        "which stop goes on the historically busiest Saturday. Because that data covers several counties, it never decides which neighborhoods are chosen."
    )
    audit = approved.get("audit") or {}
    if audit:
        key = "plan_b_audit" if approved.get("selected_plan_key") == "plan_b_reach_weighted" else "plan_a_audit"
        res = audit.get(key) or {}
        out.append(
            "**Independent check (report-only).** A separate reviewer, using Census data the planner never sees, checked whether the "
            "people near these stops match the people in the county's highest-need neighborhoods, which is how you tell a plan "
            "that follows need from one that follows a proxy. It cannot change the plan: race is checked after the fact, never used to choose. "
            + (res.get("verdict") or "") + " " + (res.get("county_context") or "")
        )
    out.append(
        "**Scale check.** Every figure is labeled with the level it comes from: neighborhood (census tract), regional (several counties), "
        "or a 12 km air-quality grid. Only neighborhood-level data ranks neighborhoods."
    )

    out.append("## 7. What the data cannot tell you")
    for line in approved.get("what_we_could_not_tell_you", []):
        out.append(f"- {line}")
    out.append("- Neighborhood names come from ZIP codes and Chicago community-area numbering and may be approximate near boundaries.")
    out.append("- Exact parking spots are not in the data; the outreach lead confirms each location.")
    return "\n\n".join(out)


def _top_share(stops: list[dict[str, Any]], total: int | None) -> str:
    ranks = [s.get("county_rank") for s in stops if s.get("county_rank")]
    if not ranks or not total:
        return "of the county"
    pct = max(1, round(100 * (sum(ranks) / len(ranks)) / total))
    return f"{pct}%"


def posters(approved: dict[str, Any], plan: dict[str, Any]) -> str:
    seasonal = plan.get("seasonal") or {}
    high = seasonal.get("high_viruses") or []
    out = [f"# Posters and messages (English / Español): {approved['month_name']}"]
    out.append(
        "Fill in the time and exact spot before printing. "
        + ("This month's flyers lead with " + " and ".join(high) + " season, based on past years of regional ER data."
           if high else "This month's flyers focus on blood pressure and blood sugar checks.")
    )
    lead_en = {
        "Flu": "Flu season is here.", "RSV": "RSV is going around.", "COVID": "COVID is going around.",
    }
    lead_es = {
        "Flu": "Llegó la temporada de gripe.", "RSV": "El RSV está circulando.", "COVID": "El COVID está circulando.",
    }
    for s in approved["selected_plan"]["stops"]:
        op = s.get("operational_profile", {})
        asked = _spanish_requested(approved, s["geo_id"])
        bilingual = asked or any("Spanish" == l for l in op.get("languages", []))
        place = s["neighborhood"]
        en_lead = " ".join(lead_en[h] for h in high if h in lead_en)
        es_lead = " ".join(lead_es[h] for h in high if h in lead_es)
        extra_en = " Ask about flu shots and breathing checks." if high else ""
        extra_es = " Pregunte por vacunas contra la gripe y revisión de la respiración." if high else ""
        out.append(f"## {_d(s['date'])}: {place}")
        out.append(f"**Outreach:** {op.get('recommended_channel', '')}. "
                   + ("Print English and Spanish side by side." if bilingual else "Lead with English; have Spanish copies on hand.")
                   + (" (Spanish requested by the outreach lead.)" if asked else ""))
        for n in _stop_notes(approved, s["geo_id"], "materials_note"):
            out.append(f"**Outreach lead's note:** {n.get('note_text', '')}")
        out.append("### Poster (English)")
        out.append(
            f"**FREE HEALTH CHECK THIS SATURDAY**\n\n"
            f"{en_lead + ' ' if en_lead else ''}Get your blood pressure and blood sugar checked for free.{extra_en} "
            f"No insurance needed. No appointment needed. Everyone is welcome.\n\n"
            f"- **When:** {_d(s['date'])}, [time]\n- **Where:** [exact spot], {place}\n- **Cost:** Free"
        )
        out.append("### Cartel (Español)")
        out.append(
            f"**CHEQUEO DE SALUD GRATIS ESTE SÁBADO**\n\n"
            f"{es_lead + ' ' if es_lead else ''}Revise su presión arterial y su azúcar en la sangre gratis.{extra_es} "
            f"No necesita seguro médico ni cita. Todos son bienvenidos.\n\n"
            f"- **Cuándo:** {_d_es(s['date'])}, [hora]\n- **Dónde:** [lugar exacto], {place}\n- **Costo:** Gratis"
        )
        out.append("### Text message")
        out.append(
            f"EN: Free blood pressure & blood sugar checks {_d(s['date'])} at [spot], {place}. No insurance or appointment needed.\n\n"
            f"ES: Chequeo gratis de presión y azúcar el {_d_es(s['date'])} en [lugar], {place}. Sin seguro ni cita."
        )
    out.append("## Timing checklist")
    out.append("- **2 weeks before:** confirm the exact spot and time; drop flyers with community partners (churches, stores, schools).")
    out.append("- **1 week before:** paper flyers where internet access is low; text messages where it is high.")
    out.append("- **2 days before:** reminder texts and social posts; confirm interpreters for bilingual stops.")
    return "\n\n".join(out)


def site_briefs(approved: dict[str, Any], plan: dict[str, Any]) -> str:
    seasonal = plan.get("seasonal") or {}
    out = [f"# Van site briefs: {approved['month_name']}"]
    out.append("For the nurse practitioner and driver. Places, not patients: these describe the neighborhood, not any person.")
    if seasonal.get("screening_focus"):
        out.append("**This month's prep focus:** " + " ".join(seasonal["screening_focus"]))
    for s in approved["selected_plan"]["stops"]:
        op = s.get("operational_profile", {})
        refs = (approved.get("referrals_by_stop", {}).get(s["geo_id"]) or {}).get("referrals", [])
        conds = ", ".join(f"{c['condition']} ({c['modeled_pct']}%)" for c in op.get("top_modeled_conditions", []))
        out.append(f"## {_d(s['date'])}: {s['neighborhood']}")
        if s.get("zip_code"):
            out.append(f"ZIP {s['zip_code']} · census tract {s.get('tract_number')} (for reference)")
        out.append(f"- **Parking spot:** [confirm with outreach lead]{' · nearest landmark clinic: ' + refs[0]['site_name'] + ', ' + str(refs[0].get('address') or '') if refs else ''}")
        out.append(
            f"- **Who lives here:** {_fmt(s.get('pct_uninsured'), '%')} of adults uninsured; {_fmt(s.get('pct_age_65_plus'), '%')} are 65+; "
            f"{_fmt(s.get('pct_no_vehicle'), '%')} of households have no car; {_fmt(s.get('pct_limited_english'), '%')} of households have limited English"
        )
        out.append(f"- **Screenings to prep:** blood pressure and blood sugar; most common modeled conditions here: {conds}")
        if op.get("recommended_shift"):
            out.append(f"- **Suggested hours:** {op['recommended_shift']}")
        for k in op.get("clinical_loadout") or []:
            out.append(f"- **Pack:** {k}")
        out.append(f"- **Setup:** {op.get('accessibility_setup', '')}")
        if op.get("recommended_channel"):
            out.append(f"- **Get the word out:** {op['recommended_channel']}")
        if s.get("hpsa_designated") and s.get("hpsa_score") is not None:
            out.append(f"- **Federal shortage area:** yes, HPSA score {int(s['hpsa_score'])} of 25 (higher means a worse shortage of primary-care providers)")
        elif "hpsa_designated" in s:
            out.append("- **Federal shortage area:** no active designation (that is not proof there are enough providers)")
        if s.get("safety_net_sites_5km") is not None:
            hrs = s.get("safety_net_hours_5km") or 0
            n5 = s["safety_net_sites_5km"]
            out.append("- **Clinic capacity nearby:** no safety-net clinic within 5 km, so referrals will mean a trip" if n5 == 0 else
                       f"- **Clinic capacity nearby:** {n5} safety-net clinic site{'s' if n5 != 1 else ''} within 5 km"
                       f"{', about ' + str(int(hrs)) + ' open hours a week combined' if hrs else ''}")
        if s.get("border_clinic_closer"):
            out.append(f"- **Across the county line:** the nearest safety-net clinic is outside the county and "
                       f"{s.get('cross_border_km_saved')} km closer than the nearest in-county one; refer there when it is easier to reach.")
        langs = list(op.get("languages", ["English"]))
        if _spanish_requested(approved, s["geo_id"]) and "Spanish" not in langs:
            langs = ["English", "Spanish (requested by outreach lead)"]
        out.append(f"- **Languages:** {', '.join(langs)}")
        for n in _stop_notes(approved, s["geo_id"], "materials_note"):
            out.append(f"- **Outreach lead's note:** {n.get('note_text', '')}")
        if s.get("timing_note"):
            out.append(f"- **Timing:** {s['timing_note']}")
        if refs:
            out.append("- **Refer people to (nearest clinics that serve uninsured patients):**")
            for r in refs:
                hrs = r.get("TOT_OPER_HR_PER_WEEK")
                out.append(
                    f"  - {r['site_name']}, {r.get('address') or 'address not listed'} "
                    f"({r['straight_line_km']} km straight-line{', ' + str(int(hrs)) + ' hrs/week' if hrs else ''})"
                )
    return "\n\n".join(out)


LEAD_EN = {"Flu": "Flu season is here.", "RSV": "RSV is going around.", "COVID": "COVID is going around."}
LEAD_ES = {"Flu": "Llegó la temporada de gripe.", "RSV": "El RSV está circulando.", "COVID": "El COVID está circulando."}


def poster_pages(approved: dict[str, Any], plan: dict[str, Any]) -> list[dict[str, Any]]:
    """Structured content for the printable posters: one entry per stop, with the languages to print.

    Spanish is required where 5%+ of households have limited English (the stop's operational
    profile lists it); elsewhere it is a recommended backup the user can switch on.
    """
    high = (plan.get("seasonal") or {}).get("high_viruses") or []
    pages = []
    for s in approved["selected_plan"]["stops"]:
        langs = (s.get("operational_profile") or {}).get("languages", ["English"])
        d = date.fromisoformat(s["date"])
        meses = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
                 "septiembre", "octubre", "noviembre", "diciembre"]
        pages.append({
            "geo_id": s["geo_id"],
            "date": s["date"],
            "place": s["neighborhood"],
            "languages": ["en", "es"] if ("Spanish" in langs or _spanish_requested(approved, s["geo_id"])) else ["en"],
            "spanish_backup_recommended": "Spanish" not in langs and not _spanish_requested(approved, s["geo_id"]),
            "spanish_requested": _spanish_requested(approved, s["geo_id"]),
            "en": {
                "weekday": d.strftime("%A"),
                "month_day": d.strftime("%B %-d"),
                "lead": " ".join(LEAD_EN[h] for h in high if h in LEAD_EN),
                "extra": "Ask about flu shots and breathing checks." if high else "",
            },
            "es": {
                "weekday": "Sábado",
                "month_day": f"{d.day} de {meses[d.month - 1]}",
                "lead": " ".join(LEAD_ES[h] for h in high if h in LEAD_ES),
                "extra": "Pregunte por vacunas contra la gripe y revisión de la respiración." if high else "",
            },
        })
    return pages
