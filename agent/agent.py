"""Van Planner ADK multi-agent orchestration.

Architecture:
- Root Coordinator (LlmAgent): negotiates with Maria, triggers month planning,
  handles Escalation Gate, requires explicit consent before field notes apply,
  and routes approved plans to the Communicator.
- plan_month_workflow (ADK Workflow tool, timeout=120.0):
  1. Parallel Evidence Nodes: gather_burden, gather_access, gather_trend
     (each writes a distinct session.state key).
  2. Planner Node: runs score_tracts (40/35/25) & build_schedules (Plan A & B).
     Never sees demographic/race columns.
  3. Bounded Audit & Scale-Check Loop (max 3 revisions):
     - Scale Checker validates spatial scales (tract vs. HSA vs. 12 km grid).
     - Equity Auditor (isolated) runs equity_audit() against ACS demographics.
     - If Plan v1 is rejected, Planner revises into Plan v2 and logs revision_history.
- equity_auditor_agent (LlmAgent, include_contents='none'):
  Context-isolated reviewer that interprets demographic audit findings.
- scale_checker_agent (LlmAgent):
  Hedge, cite, refuse if unsure—conflicting prompt with Communicator.
- communicator_agent (LlmAgent):
  Warm, plain, 6th-grade EN/ES writer that generates the Monthly Plan Report,
  Neighborhood Outreach Kit, and Van Site Brief after approval.
"""

from __future__ import annotations

import json
from typing import Any

from google.adk import Event, Workflow
from google.adk.agents import Context, LlmAgent
from google.adk.runners import InMemoryRunner
from google.adk.tools import ToolContext
from google.adk.workflow import START, node
from pydantic import BaseModel, Field

from .config import SETTINGS
from .data_client import fetch_tract_access, fetch_tract_burden
from .tools import (
    apply_field_input,
    build_schedules,
    equity_audit,
    exposure_summary,
    nearby_referrals,
    score_tracts,
    trend_summary,
)


# ---------------------------------------------------------------------------
# Workflow Input Schema
# ---------------------------------------------------------------------------
class PlanMonthInput(BaseModel):
    month: str = Field(
        ...,
        description="Target planning month, e.g. '2027-01' or 'January 2027'.",
    )
    county_fips: str = Field(
        default=SETTINGS.county_fips,
        description="Five-digit county FIPS code (default '17031' Cook County, IL).",
    )


# ---------------------------------------------------------------------------
# Parallel Evidence Nodes (distinct state keys)
# ---------------------------------------------------------------------------
@node
async def gather_burden(ctx: Context) -> Event:
    raw_input = ctx.state.get("input", {})
    if isinstance(raw_input, str):
        raw_input = json.loads(raw_input)
    fips = raw_input.get("county_fips", SETTINGS.county_fips)
    tracts = fetch_tract_burden(fips)
    ctx.state["burden"] = {
        "scale": "census_tract",
        "tract_count": len(tracts),
        "tracts": tracts,
    }
    return Event(message=f"Burden gathered for {len(tracts)} tracts.")


@node
async def gather_access(ctx: Context) -> Event:
    raw_input = ctx.state.get("input", {})
    if isinstance(raw_input, str):
        raw_input = json.loads(raw_input)
    fips = raw_input.get("county_fips", SETTINGS.county_fips)
    access = fetch_tract_access(fips)
    ctx.state["access"] = {
        "scale": "census_tract (straight-line upper bound)",
        "tract_count": len(access),
        "access": access,
    }
    return Event(message=f"Access gathered for {len(access)} tracts.")


@node
async def gather_trend(ctx: Context) -> Event:
    raw_input = ctx.state.get("input", {})
    if isinstance(raw_input, str):
        raw_input = json.loads(raw_input)
    fips = raw_input.get("county_fips", SETTINGS.county_fips)
    resp = trend_summary(fips)
    air = exposure_summary(fips)
    ctx.state["trend"] = {
        **resp,
        "air_quality_12km_grid": air,
    }
    return Event(message="Regional HSA respiratory trend and 12 km PM2.5 grid summarized.")


# ---------------------------------------------------------------------------
# Planner + Bounded Audit / Scale-Check Node
# ---------------------------------------------------------------------------
@node
async def plan_and_validate(ctx: Context) -> Event:
    raw_input = ctx.state.get("input", {})
    if isinstance(raw_input, str):
        raw_input = json.loads(raw_input)
    month = raw_input.get("month", "2027-01")
    fips = raw_input.get("county_fips", SETTINGS.county_fips)
    field_inputs = list(ctx.state.get("field_inputs") or [])

    scored = score_tracts(fips)
    revisions: list[dict[str, Any]] = []
    current_notes = list(field_inputs)
    plan_payload: dict[str, Any] = {}
    audit_payload: dict[str, Any] = {}
    scale_payload: dict[str, Any] = {}

    for attempt in range(1, SETTINGS.max_plan_revisions + 1):
        plan_payload = build_schedules(month, scored["tracts"], current_notes)

        # Context-isolated Equity Audit (sees demographics Planner never sees)
        audit_a = equity_audit(plan_payload["plan_a_severity_first"]["stops"], fips)
        audit_b = equity_audit(plan_payload["plan_b_reach_weighted"]["stops"], fips)
        audit_payload = {
            "attempt": attempt,
            "plan_a_audit": audit_a,
            "plan_b_audit": audit_b,
            "any_disparity_flagged": (not audit_a["audit_passed"]) or (not audit_b["audit_passed"]),
        }

        # Scale Check: verify every stop carries scale metadata & no HSA ranking leak
        missing_scale = [
            s["geo_id"]
            for s in plan_payload["plan_a_severity_first"]["stops"] + plan_payload["plan_b_reach_weighted"]["stops"]
            if "scale" not in s
        ]
        scale_payload = {
            "attempt": attempt,
            "passed": len(missing_scale) == 0,
            "missing_scale_tracts": missing_scale,
            "regional_trend_note": "Regional HSA trend used for timing/messaging only, never tract ranking.",
        }

        if scale_payload["passed"] and (not audit_payload["any_disparity_flagged"] or attempt == SETTINGS.max_plan_revisions):
            revisions.append({
                "attempt": attempt,
                "status": "accepted" if not audit_payload["any_disparity_flagged"] else "accepted_with_escalation_flag",
                "audit_a_passed": audit_a["audit_passed"],
                "audit_b_passed": audit_b["audit_passed"],
            })
            break

        # Self-rejection: record rejection and adjust (e.g., flag for escalation or swap borderline stop)
        revisions.append({
            "attempt": attempt,
            "status": "rejected_by_audit",
            "flags_a": audit_a["disparity_flags"],
            "flags_b": audit_b["disparity_flags"],
        })
        # On rejection, penalize the lowest-scoring stop in Plan A to test an alternative neighborhood
        if plan_payload["plan_a_severity_first"]["stops"]:
            last_stop = plan_payload["plan_a_severity_first"]["stops"][-1]
            current_notes.append({
                "geo_id": last_stop["geo_id"],
                "rule_type": "penalize",
                "penalty": 0.05,
                "note_text": f"Auto-revision {attempt}: equity audit requested broader representation.",
            })

    # Escalation Gate evaluation, written for the outreach lead rather than for an engineer.
    # Each notice says what was found, whether it is a data problem, and what to do.
    trend = ctx.state.get("trend", {})
    notices: list[dict[str, str]] = []

    if audit_payload.get("any_disparity_flagged"):
        def _groups(audit: dict[str, Any]) -> list[str]:
            return [
                g.replace("_pop", "").title()
                for g, v in audit.get("group_comparison", {}).items()
                if v.get("below_0_80_threshold")
            ]
        parts = []
        for label, key in (("Plan A", "plan_a_audit"), ("Plan B", "plan_b_audit")):
            groups = _groups(audit_payload.get(key, {}))
            if groups:
                parts.append(f"{label} reaches fewer {', '.join(groups)} residents than their share of the county")
        tries = len(revisions)
        notices.append({
            "level": "review",
            "kind": "equity",
            "title": "Check who each plan reaches",
            "detail": (
                "; ".join(parts) + ". "
                "This is not a data error. Four stops can't mirror a whole county, and targeting the highest-need "
                "neighborhoods usually means some groups are under-represented. "
                + (f"The equity check tried {tries} versions of the plan and this was the closest it got. " if tries > 1 else "")
            ),
            "action": "Open 'Who each plan reaches' below and make sure no group you serve is being left out.",
        })

    ties = plan_payload.get("ties_detected") or []
    if ties:
        names = ", ".join(t["name_b"] for t in ties[:3])
        notices.append({
            "level": "info",
            "kind": "close_call",
            "title": f"{len(ties)} neighborhood{'s' if len(ties) != 1 else ''} nearly made the cut",
            "detail": (
                f"{names} scored almost the same as the last stop chosen, within the data's margin of error. "
                "The numbers can't decide between them; your local knowledge can."
            ),
            "action": "If you know one works better on the ground, use 'Discuss or adjust' to swap it in.",
        })

    if trend.get("escalate"):
        rising = [
            (("Flu" if name == "influenza" else name.upper()), v)
            for name, v in (trend.get("viruses") or {}).items()
            if v.get("above_baseline_and_rising")
        ]
        if rising:
            names = " and ".join(n for n, _ in rising)
            figures = "; ".join(
                f"{n}: {v['latest_pct']}% of ER visits last week vs. a recent norm of ~{v['trailing_8wk_mean']}%"
                for n, v in rising
            )
            notices.append({
                "level": "info",
                "kind": "respiratory",
                "title": f"{names} {'is' if len(rising) == 1 else 'are'} rising in the region",
                "detail": (
                    f"{figures}. This covers several counties, so it says nothing about a specific "
                    "neighborhood and doesn't change where the van goes."
                ),
                "action": "Consider adding respiratory info or masks to the outreach kit.",
            })

    escalation_reasons = [n["title"] for n in notices]

    ctx.state["month"] = month
    ctx.state["plan"] = plan_payload
    ctx.state["audit"] = audit_payload
    ctx.state["scale_check"] = scale_payload
    ctx.state["revision_history"] = revisions
    ctx.state["escalation"] = {
        "needs_escalation": any(n["level"] == "review" for n in notices),
        "reasons": escalation_reasons,
        "notices": notices,
    }
    return Event(message=f"Planned {month} in {len(revisions)} iteration(s); escalation={len(escalation_reasons) > 0}.")


plan_month_workflow = Workflow(
    name="plan_month_workflow",
    description=(
        "Runs parallel burden/access/trend evidence gathering, computes 40/35/25 Plan A & Plan B "
        "schedules for a month, runs context-isolated equity audit and scale check, and flags any escalations."
    ),
    input_schema=PlanMonthInput,
    timeout=SETTINGS.workflow_timeout_sec,
    edges=[
        (START, gather_burden),
        (START, gather_access),
        (START, gather_trend),
        (gather_burden, plan_and_validate),
        (gather_access, plan_and_validate),
        (gather_trend, plan_and_validate),
    ],
)


# ---------------------------------------------------------------------------
# Workflow Runner Tool + Negotiation / Confirmation Tools (on Coordinator)
# ---------------------------------------------------------------------------
async def plan_month(
    month: str,
    tool_context: ToolContext,
    county_fips: str = SETTINGS.county_fips,
) -> dict[str, Any]:
    """Run the parallel evidence -> planner -> audit/scale-check workflow for a month and sync state."""
    runner = InMemoryRunner(agent=plan_month_workflow)
    # Seed the inputs at session creation: ADK's workflow runner ignores run_async(state_delta=...).
    sub_session = await runner.session_service.create_session(
        app_name=runner.app_name,
        user_id="workflow_runner",
        state={
            "input": json.dumps({"month": month, "county_fips": county_fips}),
            "field_inputs": list(tool_context.state.get("field_inputs") or []),
        },
    )
    async for _ in runner.run_async(
        user_id="workflow_runner",
        session_id=sub_session.id,
        new_message=None,
    ):
        pass

    finished = await runner.session_service.get_session(
        app_name=runner.app_name, user_id="workflow_runner", session_id=sub_session.id
    )
    for key in ("month", "burden", "access", "trend", "plan", "audit", "scale_check", "revision_history", "escalation"):
        if key in finished.state:
            tool_context.state[key] = finished.state[key]

    return {
        "month": finished.state.get("month"),
        "plan": finished.state.get("plan"),
        "audit": finished.state.get("audit"),
        "scale_check": finished.state.get("scale_check"),
        "revision_history": finished.state.get("revision_history"),
        "escalation": finished.state.get("escalation"),
        "trend": finished.state.get("trend"),
    }


def propose_field_note(
    geo_id: str,
    note_text: str,
    rule_type: str,
    tool_context: ToolContext,
    target_date: str | None = None,
) -> dict[str, Any]:
    """Restate Maria's field note and check the low-turnout language safeguard WITHOUT changing the plan."""
    proposal = apply_field_input(
        geo_id=geo_id,
        note_text=note_text,
        rule_type=rule_type,
        target_date=target_date,
        confirmed=False,
    )
    tool_context.state["pending_field_input"] = proposal
    return proposal


def confirm_field_note(
    tool_context: ToolContext,
    override_to_outreach_pivot: bool = True,
) -> dict[str, Any]:
    """Commit the pending field note after Maria explicitly confirms 'yes'."""
    pending = tool_context.state.get("pending_field_input")
    if not pending:
        return {"status": "error", "message": "No pending field note to confirm."}

    rule = pending["effective_rule"]
    if rule == "outreach_pivot_recommended" and not override_to_outreach_pivot:
        rule = pending["requested_rule"]

    committed = {
        **pending,
        "rule_type": rule,
        "confirmed": True,
    }
    existing = list(tool_context.state.get("field_inputs") or [])
    existing.append(committed)
    tool_context.state["field_inputs"] = existing
    tool_context.state["pending_field_input"] = None
    return {
        "status": "committed",
        "committed_note": committed,
        "next_action": "Re-run plan_month_workflow to recalculate Plan A and Plan B with this approved rule.",
    }


def approve_schedule(
    plan_choice: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Lock Plan A ('plan_a') or Plan B ('plan_b') and fetch nearby safety-net referrals for each stop."""
    plan = tool_context.state.get("plan")
    if not plan:
        return {"status": "error", "message": "No plan generated yet. Run plan_month_workflow first."}

    key = "plan_a_severity_first" if "a" in plan_choice.lower() else "plan_b_reach_weighted"
    chosen = plan[key]
    referrals_by_stop = {
        stop["geo_id"]: nearby_referrals(stop["geo_id"], limit=3)
        for stop in chosen["stops"]
    }
    approved = {
        "month": plan["month"],
        "selected_plan_key": key,
        "selected_plan": chosen,
        "runners_up": chosen.get("runners_up", []),
        "referrals_by_stop": referrals_by_stop,
        "audit": tool_context.state.get("audit"),
        "trend": tool_context.state.get("trend"),
        "revision_history": tool_context.state.get("revision_history", []),
        "field_inputs": tool_context.state.get("field_inputs", []),
        "what_we_could_not_tell_you": [
            "Distances are straight-line upper bounds to federally recognized HRSA/CMS sites; free/county clinics are not in federal files.",
            "Burden & chronic disease rates are CDC PLACES modeled estimates, not individual patient counts.",
            "PM2.5 air quality comes from a 12 km modeling grid and cannot separate adjacent neighborhoods.",
            "Respiratory ED visit percentages come from a multi-county Health Service Area (HSA) and cannot describe a single neighborhood.",
            "No license-clean national transit travel-time dataset exists; vehicle ownership and lack-of-transport are used instead.",
        ],
    }
    tool_context.state["approved_plan"] = approved
    return {
        "status": "approved",
        "message": f"Locked {chosen['label']} for {plan['month']}. Hand off to communicator_agent to generate the 3 deliverables.",
        "approved_plan": approved,
    }


# ---------------------------------------------------------------------------
# Specialized Sub-Agents (Conflicting Prompts & Context Isolation)
# ---------------------------------------------------------------------------
equity_auditor_agent = LlmAgent(
    name="equity_auditor_agent",
    model=SETTINGS.model_name,
    include_contents="none",  # Structural isolation: cannot see Planner's reasoning
    description="Context-isolated equity auditor that interprets demographic audit ratios against Cook County.",
    instruction="""
You are the independent Equity Auditor for Cook County mobile clinic siting.
You NEVER see the Planner's reasoning. You only inspect `session.state["audit"]` and `session.state["plan"]`.
Audit data: {audit?}
Plan data: {plan?}

Rules:
- Report the exact demographic representation ratios honestly, even when uncomfortable.
- Flag any group below the 0.80 federal four-fifths benchmark.
- Never defend the plan; state clearly whether Plan A or Plan B has fewer disparities.
""",
    output_key="audit_narrative",
)

scale_checker_agent = LlmAgent(
    name="scale_checker_agent",
    model=SETTINGS.model_name,
    description="Strict epidemiological scale reviewer that hedges, cites, and refuses overreach.",
    instruction="""
You are the Clinical & Statistical Scale Reviewer.
Your tone is strict, cautious, and technical: HEDGE, CITE, and REFUSE any claim finer than its source data.
Plan: {plan?}
Trend: {trend?}
Scale check: {scale_check?}

Rules:
- Every tract statistic must be labeled 'census tract (CDC PLACES modeled)' or 'straight-line upper bound to nearest federally recognized site'.
- Respiratory trends from disease_weekly are 'multi-county Health Service Area (regional)' — REFUSE any neighborhood-level respiratory claim.
- Air quality (PM2.5) is a '12 km modeling grid' — REFUSE any neighborhood-level air ranking.
""",
    output_key="scale_review",
)

communicator_agent = LlmAgent(
    name="communicator_agent",
    model=SETTINGS.model_name,
    description="Warm, bilingual (English & Spanish) outreach writer that produces the 3 post-approval deliverables.",
    instruction="""
You are the Community Outreach Communicator.
Your tone is WARM, WELCOMING, PLAIN LANGUAGE (6th-grade reading level) for neighborhood materials, and clear & structured for the report and site brief.
You ONLY run after `approved_plan` is locked: {approved_plan?}

Produce all THREE deliverables using ONLY numbers present in `approved_plan` (never invent numbers, never give individual medical advice):
1. **Monthly Plan Report** (for Maria, clinic director, funders):
   - The 4 Saturday dates, tracts, and why each stop was chosen.
   - Approved field inputs and what changed.
   - Honest scale & limitation disclosures (upper-bound straight-line distances, modeled PLACES, regional HSA trends).
   - Equity audit summary.
2. **Neighborhood Outreach Kit (English & Spanish)** (for community health workers):
   - Warm, 6th-grade level poster/flyer & short SMS copy in **English** and **Spanish** (note when `pct_limited_english` is high).
   - Outreach channel guidance based on `pct_no_internet` (paper/in-person where high).
   - 2-week-out and week-of timing checklist (incorporating regional respiratory lead-ins if `trend.escalate` is true).
3. **Van Site Brief** (for the nurse practitioner & driver):
   - Stop profile (places, not patients): uninsured 18-64, no-vehicle & lack-of-transport, `pct_age_65_plus`, `pct_limited_english`.
   - Top screenings to prep (BP, diabetes, asthma/COPD).
   - 3 nearest safety-net referral sites from `referrals_by_stop` with `TOT_OPER_HR_PER_WEEK` and `SITE_POP_TYP_DESC`.
""",
    output_key="outputs",
)


# ---------------------------------------------------------------------------
# Optional MCP Toolbox Integration (Google-managed MCP server)
# ---------------------------------------------------------------------------
def _build_mcp_tools() -> list[Any]:
    """Attach MCPToolset when TOOLBOX_URL is configured (Cloud Run / Agent Runtime / Cloud Shell)."""
    if not SETTINGS.toolbox_url:
        return []
    try:
        from google.adk.tools.mcp_tool.mcp_session_manager import StreamableHTTPConnectionParams
        from google.adk.tools.mcp_tool.mcp_toolset import MCPToolset
    except ImportError as exc:
        raise RuntimeError(
            "TOOLBOX_URL is set, but the 'mcp' package is missing. Run: pip install mcp"
        ) from exc

    mcp_url = SETTINGS.toolbox_url.rstrip("/")
    if not mcp_url.endswith("/mcp"):
        mcp_url = f"{mcp_url}/mcp"

    return [
        MCPToolset(
            connection_params=StreamableHTTPConnectionParams(url=mcp_url),
            tool_filter=[
                "get_tract_burden",
                "get_tract_access",
                "get_trend",
                "get_care_sites",
                "get_exposure_summary",
            ],
        )
    ]


# ---------------------------------------------------------------------------
# Root Coordinator Agent (Required entrypoint for ADK & Agent Runtime)
# ---------------------------------------------------------------------------
root_agent = LlmAgent(
    name="van_planner_coordinator",
    model=SETTINGS.model_name,
    description="Coordinator for Cook County Mobile Screening Van Planner.",
    instruction="""
You are Van Planner, helping Maria (Cook County community health outreach lead) plan 4 Saturday mobile screening stops for a month.

Strict Rules:
1. NEVER do arithmetic or invent numbers. Always call `plan_month(month=...)` (e.g. `month="2027-01"`) and cite tool outputs. You may also use MCP Toolbox SQL tools (`get_care_sites`, `get_tract_burden`, `get_exposure_summary`, etc.) to answer Maria's ad-hoc follow-up questions about specific clinics or neighborhoods.
2. Always present BOTH Plan A (Severity-First) and Plan B (Reach-Weighted) with exact dates, tracts, scores, and scale tags.
3. Surface any `escalation` flags (equity audit < 0.80, tract ties, regional HSA respiratory surge) and ask Maria how she wants to proceed.
4. Negotiation & Consent: When Maria asks a question ("why not Austin?") or shares field knowledge ("Cicero Ave has construction", "low turnout in Pilsen"), call `propose_field_note` first. NEVER change the plan until she explicitly says Yes—then call `confirm_field_note` and re-run `plan_month`.
5. Confirmation & Outputs: When Maria approves Plan A or Plan B, call `approve_schedule` and transfer to `communicator_agent` to generate the Monthly Plan Report, Bilingual (EN/ES) Outreach Kit, and Van Site Brief.
6. Places, not people: never give medical advice to an individual.
""",
    tools=[
        plan_month,
        propose_field_note,
        confirm_field_note,
        approve_schedule,
        *_build_mcp_tools(),
    ],
    sub_agents=[
        equity_auditor_agent,
        scale_checker_agent,
        communicator_agent,
    ],
)
