"""Lean FastAPI backend for Van Planner (Cook County, IL).

Run from repo root:
    python3 -m ui.app
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel

load_dotenv(Path(__file__).resolve().parent.parent / "agent" / ".env")

from google.adk.runners import InMemoryRunner  # noqa: E402
from agent.agent import communicator_agent, plan_month_workflow  # noqa: E402
from agent.config import SETTINGS  # noqa: E402
from agent.tools import apply_field_input, nearby_referrals  # noqa: E402

app = FastAPI(title="Van Planner — Cook County Mobile Screening")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Per-session state store (lightweight for single-instance demo / Cloud Shell)
SESSION_STATE: dict[str, Any] = {
    "field_inputs": [],
    "pending_field_input": None,
}

UI_DIR = Path(__file__).resolve().parent


class PlanRequest(BaseModel):
    month: str = "2027-01"
    county_fips: str = SETTINGS.county_fips


class ProposeNoteRequest(BaseModel):
    geo_id: str
    note_text: str
    rule_type: str = "low_turnout"
    target_date: str | None = None


class ConfirmNoteRequest(BaseModel):
    override_to_outreach_pivot: bool = True


class ApproveRequest(BaseModel):
    plan_choice: str = "plan_a"


@app.get("/")
async def serve_index() -> FileResponse:
    return FileResponse(UI_DIR / "index.html")


@app.post("/api/plan")
async def generate_plan(req: PlanRequest) -> dict[str, Any]:
    runner = InMemoryRunner(agent=plan_month_workflow)
    # Seed the inputs at session creation: ADK's workflow runner ignores run_async(state_delta=...).
    sub = await runner.session_service.create_session(
        app_name=runner.app_name,
        user_id="ui_user",
        state={
            "input": json.dumps({"month": req.month, "county_fips": req.county_fips}),
            "field_inputs": list(SESSION_STATE.get("field_inputs") or []),
        },
    )
    async for _ in runner.run_async(
        user_id="ui_user",
        session_id=sub.id,
        new_message=None,
    ):
        pass
    done = await runner.session_service.get_session(app_name=runner.app_name, user_id="ui_user", session_id=sub.id)
    for k in ("month", "plan", "audit", "scale_check", "revision_history", "escalation", "trend"):
        SESSION_STATE[k] = done.state.get(k)

    return {
        "month": SESSION_STATE.get("month"),
        "plan": SESSION_STATE.get("plan"),
        "audit": SESSION_STATE.get("audit"),
        "scale_check": SESSION_STATE.get("scale_check"),
        "revision_history": SESSION_STATE.get("revision_history"),
        "escalation": SESSION_STATE.get("escalation"),
        "trend": SESSION_STATE.get("trend"),
        "field_inputs": SESSION_STATE.get("field_inputs", []),
    }


@app.post("/api/propose_note")
async def propose_note(req: ProposeNoteRequest) -> dict[str, Any]:
    proposal = apply_field_input(
        geo_id=req.geo_id,
        note_text=req.note_text,
        rule_type=req.rule_type,
        target_date=req.target_date,
        confirmed=False,
    )
    SESSION_STATE["pending_field_input"] = proposal
    return proposal


@app.post("/api/confirm_note")
async def confirm_note(req: ConfirmNoteRequest) -> dict[str, Any]:
    pending = SESSION_STATE.get("pending_field_input")
    if not pending:
        return {"status": "error", "message": "No pending field note."}
    rule = pending["effective_rule"]
    if rule == "outreach_pivot_recommended" and not req.override_to_outreach_pivot:
        rule = pending["requested_rule"]
    committed = {**pending, "rule_type": rule, "confirmed": True}
    SESSION_STATE["field_inputs"].append(committed)
    SESSION_STATE["pending_field_input"] = None

    month = SESSION_STATE.get("month") or "2027-01"
    return await generate_plan(PlanRequest(month=month))


@app.post("/api/clear_notes")
async def clear_notes() -> dict[str, Any]:
    """Drop every confirmed field note and rebuild the plans for the current month."""
    SESSION_STATE["field_inputs"] = []
    SESSION_STATE["pending_field_input"] = None
    month = SESSION_STATE.get("month") or "2027-01"
    return await generate_plan(PlanRequest(month=month))


def _render_deterministic_deliverables(approved: dict[str, Any]) -> dict[str, str]:
    """Deterministic fallback deliverables when running without live Gemini credentials."""
    chosen = approved["selected_plan"]
    stops = chosen["stops"]
    audit = approved.get("audit") or {}
    trend = approved.get("trend") or {}

    stop_lines = "\n".join(
        f"- **Sat {s['date']} — {s['neighborhood']} (`{s['geo_id']}`):** Need {s['need_score']}, "
        f"{s.get('pct_uninsured')}% uninsured (18-64 modeled), {s.get('km_to_safety_net')} km to nearest federally recognized safety-net site (upper bound)."
        for s in stops
    )
    runner_lines = "\n".join(
        f"- **{r['neighborhood']} (`{r['geo_id']}`):** {r['why_not_selected']}"
        for r in approved.get("runners_up", [])
    )
    disclosures = "\n".join(f"- {d}" for d in approved.get("what_we_could_not_tell_you", []))

    report = (
        f"# Monthly Plan Report — {approved['month']} ({chosen['label']})\n\n"
        f"## 1. Selected 4-Saturday Schedule\n{stop_lines}\n\n"
        f"## 2. Why Each Stop Beat Runners-Up\n{runner_lines or '- No runners-up recorded.'}\n\n"
        f"## 3. Equity Audit (Context-Isolated)\n"
        f"- Audit passed (0.80 benchmark): **{not audit.get('any_disparity_flagged', False)}**\n"
        f"- Regional HSA trend escalation: **{trend.get('escalate', False)}**\n\n"
        f"## 4. What We Could Not Tell You (Scale & Data Limitations)\n{disclosures}"
    )

    kit_sections = []
    for s in stops:
        op = s.get("operational_profile", {})
        kit_sections.append(
            f"### {s['date']} — {s['neighborhood']}\n"
            f"- **Languages:** {', '.join(op.get('languages', ['English']))}\n"
            f"- **Channel:** {op.get('recommended_channel')}\n"
            f"- **English Flyer:** *Free health screenings (blood pressure & blood sugar) this Saturday {s['date']}! No insurance needed. Walk-ins welcome.*\n"
            f"- **Spanish Flyer:** *¡Exámenes de salud gratuitos (presión arterial y azúcar) este sábado {s['date']}! No necesita seguro médico. Todos son bienvenidos.*"
        )
    outreach_kit = f"# Neighborhood Outreach Kit (EN/ES) — {approved['month']}\n\n" + "\n\n".join(kit_sections)

    brief_sections = []
    for s in stops:
        op = s.get("operational_profile", {})
        refs = approved["referrals_by_stop"].get(s["geo_id"], {}).get("referrals", [])
        ref_lines = "\n".join(
            f"  - {r['site_name']} ({r['straight_line_km']} km upper bound, {r.get('TOT_OPER_HR_PER_WEEK', 'N/A')} hrs/wk)"
            for r in refs
        )
        conds = ", ".join(f"{c['condition']} ({c['modeled_pct']}%)" for c in op.get("top_modeled_conditions", []))
        brief_sections.append(
            f"### {s['date']} — {s['neighborhood']} (`{s['geo_id']}`)\n"
            f"- **Tract Profile:** {s.get('pct_uninsured')}% uninsured (18-64), {s.get('pct_no_vehicle')}% no vehicle, {s.get('pct_age_65_plus')}% age 65+\n"
            f"- **Accessibility:** {op.get('accessibility_setup')}\n"
            f"- **Top Modeled Conditions:** {conds}\n"
            f"- **Nearest Safety-Net Referrals:**\n{ref_lines}"
        )
    site_brief = f"# Van Site Brief — {approved['month']}\n\n" + "\n\n".join(brief_sections)

    return {
        "monthly_plan_report": report,
        "neighborhood_outreach_kit": outreach_kit,
        "van_site_brief": site_brief,
    }


@app.post("/api/approve")
async def approve_plan(req: ApproveRequest) -> dict[str, Any]:
    plan = SESSION_STATE.get("plan")
    if not plan:
        return {"status": "error", "message": "Generate a plan first."}

    key = "plan_a_severity_first" if "a" in req.plan_choice.lower() else "plan_b_reach_weighted"
    chosen = plan[key]
    referrals_by_stop = {s["geo_id"]: nearby_referrals(s["geo_id"], limit=3) for s in chosen["stops"]}
    approved = {
        "month": plan["month"],
        "selected_plan_key": key,
        "selected_plan": chosen,
        "runners_up": chosen.get("runners_up", []),
        "referrals_by_stop": referrals_by_stop,
        "audit": SESSION_STATE.get("audit"),
        "trend": SESSION_STATE.get("trend"),
        "revision_history": SESSION_STATE.get("revision_history", []),
        "field_inputs": SESSION_STATE.get("field_inputs", []),
        "what_we_could_not_tell_you": [
            "Distances are straight-line upper bounds to federally recognized HRSA/CMS sites; free/county clinics are excluded.",
            "Burden & chronic disease rates are CDC PLACES modeled estimates, not individual patient counts.",
            "PM2.5 air quality comes from a 12 km modeling grid and cannot separate adjacent neighborhoods.",
            "Respiratory ED visit percentages come from a multi-county Health Service Area (HSA) and cannot describe a single neighborhood.",
        ],
    }
    SESSION_STATE["approved_plan"] = approved

    # Use Communicator LLM agent if Vertex/API credentials exist; otherwise deterministic structured deliverables
    deliverables = _render_deterministic_deliverables(approved)
    llm_generated = False
    if os.getenv("GOOGLE_API_KEY") or os.getenv("GOOGLE_GENAI_USE_VERTEXAI"):
        try:
            from google.genai import types

            runner = InMemoryRunner(agent=communicator_agent)
            sub = await runner.session_service.create_session(
                app_name=runner.app_name, user_id="ui_user", state={"approved_plan": approved}
            )
            full_text = []
            async for ev in runner.run_async(
                user_id="ui_user",
                session_id=sub.id,
                new_message=types.Content(
                    role="user",
                    parts=[types.Part(text="Generate the Monthly Plan Report, Bilingual (EN/ES) Outreach Kit, and Van Site Brief.")],
                ),
            ):
                if ev.content and ev.content.parts:
                    full_text.extend(p.text for p in ev.content.parts if getattr(p, "text", None))
            if full_text:
                deliverables["communicator_full_markdown"] = "\n".join(full_text)
                llm_generated = True
        except Exception:
            pass

    return {
        "status": "approved",
        "llm_generated": llm_generated,
        "approved_plan": approved,
        "deliverables": deliverables,
    }


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PORT", "8080"))
    uvicorn.run(app, host="0.0.0.0", port=port)
