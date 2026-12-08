"""Lean FastAPI backend for Van Planner (Cook County, IL).

Run from repo root:
    python3 -m ui.app
"""

from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel

load_dotenv(Path(__file__).resolve().parent.parent / "agent" / ".env")

from google.adk.events import Event, EventActions  # noqa: E402
from google.adk.runners import InMemoryRunner  # noqa: E402
from google.genai import types  # noqa: E402

from agent.agent import plan_month_workflow  # noqa: E402
from agent.chat import chat_agent  # noqa: E402
from agent.config import SETTINGS  # noqa: E402
from agent.tools import apply_field_input, nearby_referrals, score_tracts  # noqa: E402

from .budget import budget_csv, compute_budget, depot_from_tracts  # noqa: E402
from .funding import funding_report  # noqa: E402
from .materials import poster_pages, posters, selection_analysis, site_briefs  # noqa: E402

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
CHAT: dict[str, Any] = {"runner": None, "session_id": None}

UI_DIR = Path(__file__).resolve().parent


def llm_configured() -> bool:
    return bool(os.getenv("GOOGLE_API_KEY") or os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "").lower() in ("1", "true"))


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


class BudgetRequest(BaseModel):
    assumptions: dict[str, Any] = {}
    poster_pages_count: int | None = None


class ChatRequest(BaseModel):
    message: str


def _payload() -> dict[str, Any]:
    return {
        "month": SESSION_STATE.get("month"),
        "plan": SESSION_STATE.get("plan"),
        "audit": SESSION_STATE.get("audit"),
        "scale_check": SESSION_STATE.get("scale_check"),
        "revision_history": SESSION_STATE.get("revision_history"),
        "escalation": SESSION_STATE.get("escalation"),
        "trend": SESSION_STATE.get("trend"),
        "field_inputs": SESSION_STATE.get("field_inputs", []),
        "chat_enabled": llm_configured(),
    }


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
    async for _ in runner.run_async(user_id="ui_user", session_id=sub.id, new_message=None):
        pass
    done = await runner.session_service.get_session(app_name=runner.app_name, user_id="ui_user", session_id=sub.id)
    for k in ("month", "plan", "audit", "scale_check", "revision_history", "escalation", "trend"):
        SESSION_STATE[k] = done.state.get(k)
    SESSION_STATE["county_fips"] = req.county_fips
    return _payload()


async def _rebuild() -> dict[str, Any]:
    return await generate_plan(PlanRequest(month=SESSION_STATE.get("month") or "2027-01",
                                           county_fips=SESSION_STATE.get("county_fips") or SETTINGS.county_fips))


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
    committed = {**pending, "rule_type": rule, "confirmed": True, "source": "form"}
    committed.pop("prompt_to_user", None)
    SESSION_STATE["field_inputs"].append(committed)
    SESSION_STATE["pending_field_input"] = None
    return await _rebuild()


@app.post("/api/clear_notes")
async def clear_notes() -> dict[str, Any]:
    """Drop every confirmed field note and rebuild the plans for the current month."""
    SESSION_STATE["field_inputs"] = []
    SESSION_STATE["pending_field_input"] = None
    return await _rebuild()


# ---------------------------------------------------------------------------
# Chat
# ---------------------------------------------------------------------------
def _plan_brief() -> str:
    plan = SESSION_STATE.get("plan") or {}
    if not plan:
        return "No plan has been built yet."
    lines = [f"Month: {plan.get('month')}. {plan.get('tract_count')} neighborhoods scored."]
    for letter, key in (("A", "plan_a_severity_first"), ("B", "plan_b_reach_weighted")):
        p = plan.get(key) or {}
        lines.append(f"Plan {letter} ({p.get('short_name')}): ~{p.get('total_est_uninsured_reached')} uninsured adults.")
        for s in p.get("stops", []):
            lines.append(
                f"  - {s['date']}: {s['neighborhood']} (need rank #{s.get('county_rank')}, {s.get('pct_uninsured')}% uninsured, "
                f"{s.get('km_to_safety_net')} km to safety-net clinic). Why: {'; '.join(s.get('why_selected', []))}"
            )
        for r in (p.get("runners_up") or [])[:4]:
            lines.append(f"  - Runner-up {r['neighborhood']}: {r['why_not_selected']}")
    seasonal = plan.get("seasonal") or {}
    if seasonal.get("summary"):
        lines.append(f"Seasonal context: {seasonal['summary']}")
    notes = [n for n in SESSION_STATE.get("field_inputs") or [] if not str(n.get("note_text", "")).startswith("Auto-revision")]
    if notes:
        lines.append("Confirmed changes: " + "; ".join(f"{n.get('neighborhood')}: {n.get('note_text')} ({n.get('rule_type')})" for n in notes))
    return "\n".join(lines)


async def _chat_session() -> tuple[InMemoryRunner, Any]:
    if CHAT["runner"] is None:
        CHAT["runner"] = InMemoryRunner(agent=chat_agent)
        sess = await CHAT["runner"].session_service.create_session(app_name=CHAT["runner"].app_name, user_id="ui_user")
        CHAT["session_id"] = sess.id
    runner = CHAT["runner"]
    sess = await runner.session_service.get_session(app_name=runner.app_name, user_id="ui_user", session_id=CHAT["session_id"])
    return runner, sess


@app.post("/api/chat")
async def chat(req: ChatRequest) -> dict[str, Any]:
    if not llm_configured():
        return {
            "reply": ("Chat needs Gemini. Add GOOGLE_GENAI_USE_VERTEXAI=TRUE to agent/.env and restart. "
                      "Until then, use 'Make a change without chat' below."),
            "plan_updated": False,
        }
    if not SESSION_STATE.get("plan"):
        return {"reply": "Build the plans first, then ask me about them.", "plan_updated": False}

    runner, sess = await _chat_session()
    before = len(SESSION_STATE.get("field_inputs") or [])
    # Sync the latest plan into the chat session so the agent answers about what's on screen.
    await runner.session_service.append_event(sess, Event(
        author=chat_agent.name,  # state sync only; no content
        actions=EventActions(state_delta={
            "plan_brief": _plan_brief(),
            "plan": SESSION_STATE.get("plan"),
            "field_inputs": list(SESSION_STATE.get("field_inputs") or []),
            "county_fips": SESSION_STATE.get("county_fips") or SETTINGS.county_fips,
            "month": SESSION_STATE.get("month"),
        }),
    ))

    texts: list[str] = []
    try:
        async for ev in runner.run_async(
            user_id="ui_user",
            session_id=CHAT["session_id"],
            new_message=types.Content(role="user", parts=[types.Part(text=req.message)]),
        ):
            if ev.content and ev.content.parts and ev.author == chat_agent.name:
                texts.extend(p.text for p in ev.content.parts if getattr(p, "text", None) and not getattr(p, "thought", False))
    except Exception as exc:  # surface model/config problems in the chat instead of a 500
        msg = str(exc)
        if "NOT_FOUND" in msg or "404" in msg:
            msg = (f"the model '{SETTINGS.model_name}' isn't available at location '{os.environ.get('GOOGLE_CLOUD_LOCATION')}'. "
                   "Gemini 3.x needs ADK_MODEL_LOCATION=global in agent/.env (the default). Restart the app after changing it.")
        elif "PERMISSION_DENIED" in msg or "403" in msg:
            msg = "this project isn't allowed to call the model. Check that the Vertex AI API is enabled for the project."
        return {"reply": f"Sorry, I couldn't reach the model: {msg}", "plan_updated": False}

    done = await runner.session_service.get_session(app_name=runner.app_name, user_id="ui_user", session_id=CHAT["session_id"])
    notes = list(done.state.get("field_inputs") or [])
    reply = "\n".join(t for t in texts if t.strip()) or "Done."
    if len(notes) > before:
        SESSION_STATE["field_inputs"] = notes
        data = await _rebuild()
        return {"reply": reply, "plan_updated": True, "data": data}
    return {"reply": reply, "plan_updated": False, "pending": done.state.get("pending_field_input")}


class ChatConfirmRequest(BaseModel):
    apply_safeguard: bool = True


async def _set_chat_state(delta: dict[str, Any]) -> None:
    runner, sess = await _chat_session()
    await runner.session_service.append_event(sess, Event(author=chat_agent.name, actions=EventActions(state_delta=delta)))


@app.post("/api/chat/confirm")
async def chat_confirm(req: ChatConfirmRequest) -> dict[str, Any]:
    """The Apply button: commit the chat's pending change without another model round-trip."""
    runner, sess = await _chat_session()
    pending = sess.state.get("pending_field_input")
    if not pending:
        return {"status": "error", "message": "There's no pending change to apply."}
    rule = pending["effective_rule"]
    if rule == "outreach_pivot_recommended" and not req.apply_safeguard:
        rule = pending["requested_rule"]
    committed = {**pending, "rule_type": rule, "confirmed": True, "source": "chat"}
    committed.pop("prompt_to_user", None)
    SESSION_STATE.setdefault("field_inputs", []).append(committed)
    await _set_chat_state({"pending_field_input": None, "field_inputs": list(SESSION_STATE["field_inputs"])})
    approved_key = (SESSION_STATE.get("approved_plan") or {}).get("selected_plan_key")
    data = await _rebuild()
    return {"status": "committed", "committed": committed, "data": data,
            "materials_only": bool(pending.get("materials_only")),
            "previously_approved": {"plan_a_severity_first": "a", "plan_b_reach_weighted": "b"}.get(approved_key)}


@app.post("/api/chat/cancel")
async def chat_cancel() -> dict[str, Any]:
    await _set_chat_state({"pending_field_input": None})
    return {"status": "cancelled"}


@app.post("/api/chat/reset")
async def chat_reset() -> dict[str, Any]:
    CHAT["runner"] = None
    CHAT["session_id"] = None
    return {"status": "reset"}


# ---------------------------------------------------------------------------
# Approval & materials
# ---------------------------------------------------------------------------
WHAT_WE_COULD_NOT_TELL_YOU = [
    "Distances are straight-line to federally recognized clinics, so real travel is longer; free and county clinics are not in the federal files.",
    "Health rates are CDC PLACES model estimates for each area, not counts of patients.",
    "Air quality comes from a 12 km model grid and cannot tell neighboring areas apart, so it is not used for ranking.",
    "Emergency-room respiratory data covers several counties, so it shapes timing and messaging only.",
]


@app.post("/api/approve")
async def approve_plan(req: ApproveRequest) -> dict[str, Any]:
    plan = SESSION_STATE.get("plan")
    if not plan:
        return {"status": "error", "message": "Generate a plan first."}

    key = "plan_b_reach_weighted" if req.plan_choice.strip().lower() in ("b", "plan_b", "plan b") else "plan_a_severity_first"
    chosen = plan[key]
    referrals_by_stop = {s["geo_id"]: nearby_referrals(s["geo_id"], limit=3) for s in chosen["stops"]}
    approved = {
        "month": plan["month"],
        "month_name": date.fromisoformat(chosen["stops"][0]["date"]).strftime("%B %Y") if chosen["stops"] else plan["month"],
        "selected_plan_key": key,
        "selected_plan": chosen,
        "runners_up": chosen.get("runners_up", []),
        "referrals_by_stop": referrals_by_stop,
        "audit": SESSION_STATE.get("audit"),
        "trend": SESSION_STATE.get("trend"),
        "revision_history": SESSION_STATE.get("revision_history", []),
        "field_inputs": SESSION_STATE.get("field_inputs", []),
        "what_we_could_not_tell_you": WHAT_WE_COULD_NOT_TELL_YOU,
    }
    SESSION_STATE["approved_plan"] = approved
    pages = poster_pages(approved, plan)
    budget = _budget({}, sum(len(p["languages"]) for p in pages))
    return {
        "status": "approved",
        "approved_plan": approved,
        "deliverables": {
            "selection_analysis": selection_analysis(approved, plan),
            "posters": posters(approved, plan),
            "site_briefs": site_briefs(approved, plan),
            "funding": _funding(budget),
        },
        "poster_pages": pages,
        "budget": budget,
    }


def _budget(assumptions: dict[str, Any], poster_pages_count: int) -> dict[str, Any]:
    fips = SESSION_STATE.get("county_fips") or SETTINGS.county_fips
    depot = depot_from_tracts(score_tracts(fips).get("tracts", []))
    return compute_budget(SESSION_STATE["approved_plan"], SESSION_STATE["plan"], depot,
                          poster_pages_count, assumptions)


def _funding(budget: dict[str, Any]) -> str:
    fips = SESSION_STATE.get("county_fips") or SETTINGS.county_fips
    return funding_report(SESSION_STATE["approved_plan"], SESSION_STATE["plan"],
                          score_tracts(fips).get("tracts", []), fips, budget)


@app.post("/api/budget")
async def update_budget(req: BudgetRequest) -> dict[str, Any]:
    """Recompute the budget estimate with the user's own assumptions."""
    if not SESSION_STATE.get("approved_plan"):
        return {"status": "error", "message": "Approve a plan first."}
    count = req.poster_pages_count
    if count is None:
        count = sum(len(p["languages"]) for p in poster_pages(SESSION_STATE["approved_plan"], SESSION_STATE["plan"]))
    budget = _budget(req.assumptions, max(0, count))
    return {"status": "ok", "budget": budget, "report": _funding(budget), "csv": budget_csv(budget)}


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PORT", "8080"))
    uvicorn.run(app, host="0.0.0.0", port=port)
