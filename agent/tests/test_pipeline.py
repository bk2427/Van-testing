"""Offline & pre-UI test suite for Van Planner tools and ADK Workflow."""

from __future__ import annotations

import asyncio
import json
import os
import unittest

os.environ["USE_MOCK_DATA"] = "1"

from google.adk.runners import InMemoryRunner  # noqa: E402
from agent.agent import plan_month_workflow, root_agent  # noqa: E402
from agent.tools import (  # noqa: E402
    apply_field_input,
    build_schedules,
    equity_audit,
    exposure_summary,
    nearby_referrals,
    score_tracts,
    trend_summary,
)


class TestVanPlannerPipeline(unittest.TestCase):
    def test_score_tracts_weights_and_ordering(self):
        res = score_tracts("17031")
        self.assertEqual(res["weights"], {"unmet_need": 0.40, "access_gap": 0.35, "mobility_barrier": 0.25})
        self.assertEqual(res["tract_count"], 8)
        scores = [t["need_score"] for t in res["tracts"]]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_plan_a_vs_plan_b_and_spacing(self):
        scored = score_tracts("17031")["tracts"]
        plans = build_schedules("2027-01", scored)
        plan_a = plans["plan_a_severity_first"]["stops"]
        plan_b = plans["plan_b_reach_weighted"]["stops"]
        self.assertEqual(len(plan_a), 4)
        self.assertEqual(len(plan_b), 4)
        self.assertGreaterEqual(plans["min_spacing_km"], 2.5)
        # Reach-weighted Plan B should reach >= Plan A uninsured population
        self.assertGreaterEqual(
            plans["plan_b_reach_weighted"]["total_est_uninsured_reached"],
            plans["plan_a_severity_first"]["total_est_uninsured_reached"],
        )

    def test_low_turnout_language_safeguard(self):
        # Pilsen (17031843900) has 31.4% limited English -> should trigger outreach pivot recommendation
        proposal = apply_field_input(
            geo_id="17031843900",
            note_text="Nobody came to the Pilsen stop last month.",
            rule_type="low_turnout",
            confirmed=False,
        )
        self.assertEqual(proposal["effective_rule"], "outreach_pivot_recommended")
        self.assertIsNotNone(proposal["safeguard_warning"])
        self.assertIn("Add this to the decision?", proposal["prompt_to_user"])

    def test_equity_audit_and_trend_baseline(self):
        scored = score_tracts("17031")["tracts"]
        plans = build_schedules("2027-01", scored)
        audit = equity_audit(plans["plan_a_severity_first"]["stops"], "17031")
        self.assertIn("group_comparison", audit)
        self.assertIn("audit_passed", audit)

        trend = trend_summary("17031")
        self.assertEqual(trend["scale"], "multi_county_hsa_regional (never neighborhood-level)")
        self.assertTrue(trend["escalate"])  # Mock RSV uptick triggers statistical baseline

        air = exposure_summary("17031")
        self.assertEqual(air["scale"], "12km_modeling_grid (cannot separate adjacent neighborhoods)")
        self.assertIsNotNone(air["p90_to_p10_ratio"])

        # Verify runners_up and operational_profile are populated for negotiation & deliverables
        self.assertTrue(len(plans["plan_a_severity_first"]["runners_up"]) > 0)
        self.assertIn("operational_profile", plans["plan_a_severity_first"]["stops"][0])

    def test_nearby_referrals(self):
        refs = nearby_referrals("17031836800", limit=3)
        self.assertEqual(len(refs["referrals"]), 3)
        self.assertIn("TOT_OPER_HR_PER_WEEK", refs["referrals"][0])

    def test_adk_workflow_execution_and_state(self):
        async def _run():
            runner = InMemoryRunner(agent=plan_month_workflow)
            # Inputs must be seeded at session creation; the workflow runner ignores state_delta.
            session = await runner.session_service.create_session(
                app_name=runner.app_name,
                user_id="test_user",
                state={
                    "input": json.dumps({"month": "2027-03", "county_fips": "17031"}),
                    "field_inputs": [{"geo_id": "17031829000", "rule_type": "exclude", "note_text": "test"}],
                },
            )
            async for _ in runner.run_async(user_id="test_user", session_id=session.id, new_message=None):
                pass
            updated = await runner.session_service.get_session(
                app_name=runner.app_name, user_id="test_user", session_id=session.id
            )
            return updated.state

        state = asyncio.run(_run())
        self.assertEqual(state["month"], "2027-03")
        stops = state["plan"]["plan_a_severity_first"]["stops"]
        self.assertTrue(all(s["date"].startswith("2027-03") for s in stops))
        self.assertNotIn("17031829000", [s["geo_id"] for s in stops])  # excluded by field note
        self.assertIn("notices", state["escalation"])

        # Verify Workflow exposes description & input_schema required for Agent Runtime / LlmAgent tool wrapping
        self.assertTrue(bool(plan_month_workflow.description))
        self.assertIsNotNone(plan_month_workflow.input_schema)
        self.assertEqual(root_agent.name, "van_planner_coordinator")


    def test_ui_approve_plan_b_and_materials(self):
        """Approving Plan B must return Plan B, and materials must name places, not tract IDs."""
        import ui.app as ui_app

        async def _run():
            await ui_app.generate_plan(ui_app.PlanRequest(month="2027-01"))
            return await ui_app.approve_plan(ui_app.ApproveRequest(plan_choice="plan_b"))

        res = asyncio.run(_run())
        self.assertEqual(res["approved_plan"]["selected_plan_key"], "plan_b_reach_weighted")
        self.assertEqual(set(res["deliverables"]), {"selection_analysis", "posters", "site_briefs"})
        for text in res["deliverables"].values():
            self.assertNotIn("17031", text)


if __name__ == "__main__":
    unittest.main()
