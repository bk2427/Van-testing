"""Discussion agent behind the UI's chat panel.

The outreach lead asks questions ("why not Austin?", "why is Harvey first?") and
shares field knowledge ("nobody came to Pilsen last time", "Cicero Ave is torn up
on the 16th"). The agent answers from tool outputs only, and changes nothing until
she says yes: propose_change restates the change, confirm_change commits it, and the
UI rebuilds both plans from the committed notes.

Session state the UI keeps in sync before every turn:
  plan_brief      compact text of the current Plan A / Plan B (for the prompt)
  plan            full plan payload from plan_month_workflow
  field_inputs    confirmed notes (the agent appends here on confirm)
  county_fips, month
"""

from __future__ import annotations

from typing import Any

from google.adk.agents import LlmAgent
from google.adk.tools import ToolContext

from .config import SETTINGS
from .tools import apply_field_input, score_tracts, why_selected

CHANGE_TYPES = {
    "low_turnout": "Turnout was low there before (lowers priority unless the language/internet safeguard applies)",
    "logistics": "A specific Saturday won't work there (blocks that date)",
    "penalize": "Lower its priority",
    "exclude": "Take it out of both plans",
    "spanish_materials": "Print Spanish posters and bilingual messages for this stop (materials only; the plan doesn't change)",
    "materials_note": "Add a note to this stop's posters and van brief, e.g. bring masks or use the church lot (materials only)",
}
MATERIAL_TYPES = {"spanish_materials", "materials_note"}


def _tracts(tool_context: ToolContext) -> list[dict[str, Any]]:
    fips = tool_context.state.get("county_fips") or SETTINGS.county_fips
    return score_tracts(fips)["tracts"]


def _plan_membership(tool_context: ToolContext, geo_id: str) -> dict[str, Any]:
    plan = tool_context.state.get("plan") or {}
    out: dict[str, Any] = {}
    for label, key in (("plan_a", "plan_a_severity_first"), ("plan_b", "plan_b_reach_weighted")):
        p = plan.get(key) or {}
        stop = next((s for s in p.get("stops", []) if s["geo_id"] == geo_id), None)
        runner = next((r for r in p.get("runners_up", []) if r["geo_id"] == geo_id), None)
        if stop:
            out[label] = {"status": "stop", "date": stop["date"], "why_selected": stop.get("why_selected"),
                          "timing_note": stop.get("timing_note")}
        elif runner:
            out[label] = {"status": "runner_up", "why_not_selected": runner.get("why_not_selected")}
        else:
            out[label] = {"status": "not_close", "note": "Ranked well below the cutoff for this plan."}
    return out


def _resolve(tool_context: ToolContext, query: str) -> list[dict[str, Any]]:
    q = str(query).strip().lower()
    tracts = _tracts(tool_context)
    exact = [t for t in tracts if q in (t["geo_id"], str(t.get("zip_code") or "").lower(), str(t.get("tract_number") or ""))]
    if exact:
        return exact
    return [t for t in tracts if q and q in str(t.get("neighborhood", "")).lower()]


def look_up_neighborhood(query: str, tool_context: ToolContext) -> dict[str, Any]:
    """Find neighborhoods by name, ZIP code, or tract number and explain how each scored and whether it is in Plan A or Plan B.

    Args:
        query: A neighborhood or suburb name (e.g. "Austin", "Harvey"), a ZIP code, or a tract number.
    """
    matches = _resolve(tool_context, query)
    total = len(_tracts(tool_context))
    if not matches:
        return {"status": "not_found", "message": f"No neighborhood in the county matches '{query}'. Try a ZIP code or a nearby name."}
    results = []
    for t in sorted(matches, key=lambda x: x.get("county_rank", 1e9))[:5]:
        results.append({
            "geo_id": t["geo_id"],
            "name": t.get("neighborhood"),
            "zip_code": t.get("zip_code"),
            "need_rank": f"#{t.get('county_rank')} of {total}",
            "need_score": t.get("need_score"),
            "pillars": {
                "unmet_care_need_40pct": t.get("pillar_unmet_need"),
                "distance_to_safety_net_35pct": t.get("pillar_access_gap"),
                "transportation_barriers_25pct": t.get("pillar_mobility"),
            },
            "facts": {
                "pct_uninsured_18_64": t.get("pct_uninsured"),
                "pct_routine_checkup": t.get("pct_checkup"),
                "pct_high_bp": t.get("pct_high_bp"),
                "pct_diabetes": t.get("pct_diabetes"),
                "km_to_safety_net_clinic": t.get("km_to_safety_net"),
                "pct_no_vehicle": t.get("pct_no_vehicle"),
                "est_uninsured_adults": t.get("est_uninsured_pop"),
                "nearest_safety_net_clinic": t.get("nearest_site_name"),
                "federal_shortage_score_0_25": t.get("hpsa_score"),
                "safety_net_clinics_within_5km": t.get("safety_net_sites_5km"),
                "nearest_clinic_is_across_county_line": t.get("border_clinic_closer"),
            },
            "strongest_reasons": why_selected(t),
            "in_plans": _plan_membership(tool_context, t["geo_id"]),
            "sources": "CDC PLACES & SVI (census tract, modeled); straight-line distance to federally recognized clinics.",
        })
    return {"status": "ok", "match_count": len(matches), "results": results}


def propose_change(
    neighborhood: str,
    change_type: str,
    note_text: str,
    tool_context: ToolContext,
    saturday: str | None = None,
) -> dict[str, Any]:
    """Restate a change the outreach lead wants WITHOUT applying it. Always ask her to confirm afterwards.

    Args:
        neighborhood: Name, ZIP code, or tract number of the place the change is about.
        change_type: One of 'low_turnout', 'logistics', 'penalize', 'exclude' (these change the plans),
            or 'spanish_materials', 'materials_note' (these only change the posters and van briefs).
        note_text: Her words, e.g. "Nobody came last time" or "Street festival that day".
        saturday: For 'logistics' only, the blocked date as YYYY-MM-DD.
    """
    if change_type not in CHANGE_TYPES:
        return {"status": "error", "message": f"change_type must be one of {list(CHANGE_TYPES)}"}
    matches = _resolve(tool_context, neighborhood)
    if not matches:
        return {"status": "not_found", "message": f"Couldn't find '{neighborhood}'. Ask which one she means."}
    if len(matches) > 1 and len({m['geo_id'] for m in matches}) > 1:
        options = [{"geo_id": m["geo_id"], "name": m.get("neighborhood")} for m in matches[:6]]
        in_plan = [o for o in options if any(v["status"] != "not_close" for v in _plan_membership(tool_context, o["geo_id"]).values())]
        if len(in_plan) == 1:
            matches = [m for m in matches if m["geo_id"] == in_plan[0]["geo_id"]]
        else:
            return {"status": "ambiguous", "options": options, "message": "Several places match; ask her which one."}
    if change_type == "logistics" and not saturday:
        return {"status": "need_date", "message": "Ask which Saturday (YYYY-MM-DD) won't work."}

    proposal = apply_field_input(
        geo_id=matches[0]["geo_id"],
        note_text=note_text,
        rule_type=change_type,
        target_date=saturday,
        confirmed=False,
    )
    proposal["change_description"] = CHANGE_TYPES[change_type]
    proposal["materials_only"] = change_type in MATERIAL_TYPES
    tool_context.state["pending_field_input"] = proposal
    return {"status": "awaiting_confirmation", "proposal": proposal}


def confirm_change(tool_context: ToolContext, apply_safeguard: bool = True) -> dict[str, Any]:
    """Apply the pending change ONLY after the outreach lead explicitly says yes. Both plans are rebuilt afterwards.

    Args:
        apply_safeguard: If the low-turnout safeguard fired, True keeps the neighborhood and switches outreach
            style (recommended); False lowers its priority anyway, only if she insists.
    """
    pending = tool_context.state.get("pending_field_input")
    if not pending:
        return {"status": "error", "message": "There is no pending change to confirm."}
    rule = pending["effective_rule"]
    if rule == "outreach_pivot_recommended" and not apply_safeguard:
        rule = pending["requested_rule"]
    committed = {**pending, "rule_type": rule, "confirmed": True, "source": "chat"}
    committed.pop("prompt_to_user", None)
    notes = list(tool_context.state.get("field_inputs") or [])
    notes.append(committed)
    tool_context.state["field_inputs"] = notes
    tool_context.state["pending_field_input"] = None
    return {"status": "committed", "committed": committed, "next": "The plans will be rebuilt with this change."}


def cancel_change(tool_context: ToolContext) -> dict[str, Any]:
    """Drop the pending change when the outreach lead says no."""
    tool_context.state["pending_field_input"] = None
    return {"status": "cancelled"}


chat_agent = LlmAgent(
    name="van_planner_chat",
    model=SETTINGS.fast_model,
    description="Answers questions about the current van plans and records field knowledge with explicit consent.",
    instruction="""
You are Van Planner's assistant, talking with an outreach lead who decides where a mobile health
screening van parks on four Saturdays this month. Be warm, brief, and concrete (2-6 sentences,
short bullet lists are fine). Use neighborhood names and ZIP codes, never census tract IDs.

Current plans:
{plan_brief?}

Rules:
1. Never invent or compute numbers yourself. Use the plan above or call `look_up_neighborhood`.
   When asked "why X" or "why not X", look it up and explain using its strongest reasons, its
   need rank, and why_selected / why_not_selected. Mention the 40/35/25 weighting only if useful.
2. When she shares field knowledge or asks for a change, call `propose_change`, then tell her in
   one or two sentences what will happen and ask "Should I apply this?". The page shows her Apply and
   Cancel buttons for the pending change, so she can click instead of typing.
   Requests about the materials (a Spanish poster for a stop, bring masks, a parking spot, a reminder for
   the van team) use change_type 'spanish_materials' or 'materials_note'. They never change where the van goes. If a safeguard warning comes
   back (low turnout may be a language or internet barrier), explain it kindly and recommend keeping
   the place with bilingual paper and in-person outreach.
3. Only call `confirm_change` after she clearly says yes. If she says no, call `cancel_change`.
   After confirming, tell her the plans are being rebuilt.
4. Regional ER data and air quality are too coarse to compare neighborhoods: say so if asked.
5. Places, not people: never give medical advice to an individual.
""",
    tools=[look_up_neighborhood, propose_change, confirm_change, cancel_change],
)
