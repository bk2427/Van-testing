"""Quick pre-UI smoke script: simulates Month Selection -> Negotiation -> Confirmation -> Outputs."""

from __future__ import annotations

import json
import os

os.environ.setdefault("USE_MOCK_DATA", "1")

from agent.tools import (
    apply_field_input,
    build_schedules,
    equity_audit,
    nearby_referrals,
    score_tracts,
    trend_summary,
)


def main() -> None:
    month = "2027-01"
    print(f"=== 1. MONTH SELECTION ({month}, Cook County 17031) ===")
    scored = score_tracts("17031")
    plans = build_schedules(month, scored["tracts"])
    trend = trend_summary("17031")
    audit_a = equity_audit(plans["plan_a_severity_first"]["stops"], "17031")
    audit_b = equity_audit(plans["plan_b_reach_weighted"]["stops"], "17031")

    print("Plan A (Severity-First):", [(s["date"], s["neighborhood"], s["need_score"]) for s in plans["plan_a_severity_first"]["stops"]])
    print("Plan B (Reach-Weighted):", [(s["date"], s["neighborhood"], s["est_uninsured_pop"]) for s in plans["plan_b_reach_weighted"]["stops"]])
    print("Equity Audit A passed:", audit_a["audit_passed"], audit_a["disparity_flags"])
    print("Equity Audit B passed:", audit_b["audit_passed"], audit_b["disparity_flags"])
    print("Trend Escalation:", trend["escalate"], trend["escalation_reasons"])

    print("\n=== 2. NEGOTIATION (Maria adds field note on Pilsen) ===")
    proposal = apply_field_input("17031843900", "Nobody came to Pilsen last month", "low_turnout", confirmed=False)
    print("Restatement:", proposal["prompt_to_user"])

    print("\n=== 3. CONFIRMATION & RE-RUN ===")
    confirmed_note = {**proposal, "rule_type": "exclude", "confirmed": True}
    plans_v2 = build_schedules(month, scored["tracts"], field_inputs=[confirmed_note])
    print("Updated Plan A:", [(s["date"], s["neighborhood"]) for s in plans_v2["plan_a_severity_first"]["stops"]])

    print("\n=== 4. APPROVAL & REFERRAL CONTEXT FOR OUTPUT MATERIALS ===")
    chosen = plans_v2["plan_a_severity_first"]
    referrals = {s["geo_id"]: nearby_referrals(s["geo_id"], limit=2)["referrals"] for s in chosen["stops"]}
    print(json.dumps({"approved_stops": len(chosen["stops"]), "referrals_loaded": list(referrals.keys())}, indent=2))


if __name__ == "__main__":
    main()
