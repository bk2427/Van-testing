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
        self.assertEqual(set(res["deliverables"]), {"selection_analysis", "posters", "site_briefs", "funding"})
        for text in res["deliverables"].values():
            self.assertNotIn("17031", text)

    def test_audit_is_report_only_and_funding_report(self):
        """Race is an audit of the output: it must never change which stops are chosen."""
        import ui.app as ui_app
        from agent.tools import build_schedules, score_tracts

        async def _run():
            await ui_app.generate_plan(ui_app.PlanRequest(month="2027-01"))
            return await ui_app.approve_plan(ui_app.ApproveRequest(plan_choice="plan_a"))

        res = asyncio.run(_run())
        state = ui_app.SESSION_STATE
        self.assertEqual(state["audit"]["mode"], "report_only")
        self.assertFalse(state["revision_history"][-1]["plan_changed_by_audit"])
        # The workflow's stops equal a plain need-only build with no audit in the loop.
        plain = build_schedules("2027-01", score_tracts("17031")["tracts"], [], seasonal=state["trend"].get("seasonal"))
        for key in ("plan_a_severity_first", "plan_b_reach_weighted"):
            self.assertEqual([s["geo_id"] for s in state["plan"][key]["stops"]],
                             [s["geo_id"] for s in plain[key]["stops"]])
        self.assertFalse(any(str(n.get("note_text", "")).startswith("Auto-revision") for n in state.get("field_inputs") or []))
        report = res["deliverables"]["funding"]
        for heading in ("against the whole county", "Where the parking was easy", "independent check", "What this report cannot show"):
            self.assertIn(heading, report)
        self.assertIn("never used to choose", report)

    def test_chat_apply_button_spanish_poster(self):
        """A Spanish-poster request from chat is applied by the Apply button and reaches the materials,
        without changing where the van goes."""
        import ui.app as ui_app
        from agent.tools import apply_field_input
        self.addCleanup(lambda: ui_app.SESSION_STATE.update(field_inputs=[]))

        async def _run():
            ui_app.SESSION_STATE["field_inputs"] = []
            await ui_app.generate_plan(ui_app.PlanRequest(month="2027-01"))
            await ui_app.approve_plan(ui_app.ApproveRequest(plan_choice="plan_a"))
            stops_before = [s["geo_id"] for s in ui_app.SESSION_STATE["plan"]["plan_a_severity_first"]["stops"]]
            target = stops_before[1]
            pending = apply_field_input(geo_id=target, note_text="Families here asked for Spanish flyers",
                                        rule_type="spanish_materials", confirmed=False)
            pending["materials_only"] = True
            await ui_app._set_chat_state({"pending_field_input": pending})
            confirmed = await ui_app.chat_confirm(ui_app.ChatConfirmRequest())
            approved = await ui_app.approve_plan(ui_app.ApproveRequest(plan_choice="plan_a"))
            return stops_before, target, confirmed, approved

        stops_before, target, confirmed, approved = asyncio.run(_run())
        self.assertEqual(confirmed["status"], "committed")
        self.assertEqual(confirmed["previously_approved"], "a")
        self.assertTrue(confirmed["materials_only"])
        stops_after = [s["geo_id"] for s in approved["approved_plan"]["selected_plan"]["stops"]]
        self.assertEqual(stops_before, stops_after)
        page = next(p for p in approved["poster_pages"] if p["geo_id"] == target)
        self.assertEqual(page["languages"], ["en", "es"])
        self.assertTrue(page["spanish_requested"])
        self.assertIn("Spanish requested by the outreach lead", approved["deliverables"]["posters"])
        self.assertIn("Families here asked for Spanish flyers", approved["deliverables"]["selection_analysis"])

    def test_chicago_labels_with_census_place_suffix(self):
        """The ZIP table spells places 'Chicago city'; Chicago stops must still get community-area names."""
        from agent.places import build_labels
        tracts = [{"geo_id": "17031670200", "centroid_lat": 41.77, "centroid_lon": -87.66},
                  {"geo_id": "17031826401", "centroid_lat": 41.60, "centroid_lon": -87.64}]
        places = [{"geo_id": "17031670200", "zip_code": "60636", "city": "Chicago city"},
                  {"geo_id": "17031826401", "zip_code": "60426", "city": "Harvey city"}]
        labels = build_labels(tracts, places, "17031")
        self.assertEqual(labels["17031670200"]["name"], "West Englewood, Chicago 60636")
        self.assertEqual(labels["17031826401"]["name"], "Harvey 60426")

    def test_audit_compares_with_where_need_is(self):
        """The check passes a plan that matches the high-need mix and flags one that drifts from it."""
        from agent.data_client import fetch_acs_demographics
        acs = fetch_acs_demographics("17031")
        ids = [r["geo_id"] for r in acs]
        same = equity_audit([{"geo_id": g} for g in ids[:4]], "17031", need_baseline_geo_ids=ids[:4])
        self.assertTrue(same["audit_passed"])
        self.assertIn("follows where need is", same["verdict"])
        # Pick the stops with the most of one group and the baseline with the least: that must be flagged.
        by_black = sorted(acs, key=lambda r: (r.get("black_pop") or 0) / max(1, r.get("total_pop") or 1))
        drift = equity_audit([{"geo_id": r["geo_id"]} for r in by_black[-2:]], "17031",
                             need_baseline_geo_ids=[r["geo_id"] for r in by_black[:2]])
        self.assertFalse(drift["audit_passed"])
        self.assertTrue(drift["disparity_flags"])

    def test_budget_estimate_and_assumptions(self):
        """The budget is labelled an estimate, adds up, and responds to the user's assumptions."""
        import ui.app as ui_app

        async def _run():
            await ui_app.generate_plan(ui_app.PlanRequest(month="2027-01"))
            first = await ui_app.approve_plan(ui_app.ApproveRequest(plan_choice="plan_a"))
            geo = first["budget"]["chosen"]["per_stop"][0]["geo_id"]
            changed = await ui_app.update_budget(ui_app.BudgetRequest(
                assumptions={"crew": {"np": 1}, "turnout": {"low": 50, "likely": 10, "high": 30}, "miles": {geo: 0}},
                poster_pages_count=8))
            return first["budget"], changed

        base, changed = asyncio.run(_run())
        self.assertIn("not an expense report", changed["report"])
        c = base["chosen"]
        likely = sum(p["total"]["likely"] for p in c["per_stop"]) + c["printing"]
        self.assertAlmostEqual(c["month_total"]["likely"], likely, places=1)
        self.assertGreater(c["cost_per_person"]["low"], c["cost_per_person"]["high"])  # fewer people, higher cost each
        nb = changed["budget"]
        self.assertEqual(nb["assumptions"]["turnout"], {"low": 10, "likely": 30, "high": 50})
        self.assertGreater(nb["chosen"]["staff_per_saturday"], c["staff_per_saturday"])  # added a nurse practitioner
        self.assertEqual(nb["chosen"]["per_stop"][0]["mileage"], 0)
        self.assertFalse(nb["chosen"]["per_stop"][0]["miles_estimated"])
        self.assertTrue(changed["csv"].startswith("Budget estimate"))


    def test_data_guards_population_hpsa_border_and_supply(self):
        from unittest import mock
        import agent.tools as T
        from agent.fixtures import MOCK_BURDEN_TRACTS, MOCK_CARE_SITES_STATE, MOCK_TRACT_ACCESS

        burden = [dict(r) for r in MOCK_BURDEN_TRACTS]
        burden[0] = {**burden[0], "svi_total_pop": 120}            # nearly empty tract
        access = [dict(r) for r in MOCK_TRACT_ACCESS]
        for a in access:
            a["hpsa_score"] = None                                   # undesignated ...
        access[2]["hpsa_score"] = 21.0                               # ... except one tract
        first = burden[1]
        # Hospital right next to tract 2 must NOT count as a safety-net clinic; an FQHC
        # just across the county line, closer than the in-county one, must.
        sites = [dict(x) for x in MOCK_CARE_SITES_STATE] + [
            {"site_name": "Big Hospital", "site_kind": "Hospital", "address": "x",
             "lat": first["centroid_lat"], "lon": first["centroid_lon"], "TOT_OPER_HR_PER_WEEK": 168},
            {"site_name": "Over-the-line FQHC", "site_kind": "FQHC", "address": "y",
             "lat": first["centroid_lat"] + 0.0004, "lon": first["centroid_lon"], "TOT_OPER_HR_PER_WEEK": 40},
        ]
        T._SCORE_CACHE.clear()
        try:
            with mock.patch.object(T, "fetch_tract_burden", return_value=burden), \
                 mock.patch.object(T, "fetch_tract_access", return_value=access), \
                 mock.patch.object(T, "fetch_care_sites_state", return_value=sites):
                res = T.score_tracts("17031")
        finally:
            T._SCORE_CACHE.clear()
        ids = {t["geo_id"]: t for t in res["tracts"]}
        self.assertNotIn(burden[0]["geo_id"], ids)                   # under 250 residents
        self.assertEqual(res["data_guards"]["excluded_low_population_tracts"], 1)
        self.assertTrue(res["data_guards"]["hpsa_in_access_pillar"])
        t = ids[first["geo_id"]]
        self.assertNotEqual(t["nearest_site_name"], "Big Hospital")  # safety-net only
        self.assertEqual(t["nearest_site_name"], "Over-the-line FQHC")
        self.assertLess(t["km_to_safety_net"], 1.1)
        self.assertTrue(t["border_clinic_closer"])
        self.assertGreaterEqual(t["safety_net_sites_5km"], 1)
        self.assertIsNone(t["hpsa_score"])                           # no designation stays NULL
        self.assertFalse(t["hpsa_designated"])
        self.assertTrue(ids[access[2]["geo_id"]]["hpsa_designated"])

    def test_site_brief_has_ops_plan_and_outreach_thresholds(self):
        from agent.tools import stop_operational_profile
        op = stop_operational_profile({"pct_limited_english": 6.0, "pct_no_internet": 13.0, "pct_diabetes": 12.0,
                                       "pct_high_bp": 30.0, "pct_checkup": 80.0, "pct_uninsured": 20.0})
        self.assertIn("Spanish", op["languages"])                    # 5% threshold
        self.assertIn("Paper flyers", op["recommended_channel"])    # 12% threshold
        self.assertIn("enrollment navigator", op["recommended_shift"])
        self.assertTrue(any("Chronic-disease kit" in k for k in op["clinical_loadout"]))


if __name__ == "__main__":
    unittest.main()
