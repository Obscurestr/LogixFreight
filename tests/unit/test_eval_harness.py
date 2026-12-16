"""The eval harness itself (template resolution, checks, multi-turn runs) with a scripted LLM."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from agent.config import Settings
from agent.formatting import fmt_dt
from agent.llm import ScriptedLLM, text_response, tool_response
from mock_apis.store import Store
from tests.evals.run_evals import Facts, check_case, run_case, write_report

CASES = {
    c["id"]: c for c in yaml.safe_load(Path("tests/evals/cases.yaml").read_text(encoding="utf-8"))["cases"]
}


def test_cases_cover_all_acceptance_scenarios() -> None:
    assert len(CASES) >= 16
    for i in range(1, 17):
        assert any(cid.startswith(f"s{i:02d}_") for cid in CASES), f"scenario {i} missing"
    for case in CASES.values():
        assert {"id", "category", "description", "turns"} <= set(case)


def test_all_templates_resolve(store: Store) -> None:
    facts = Facts(store, "Europe/Belgrade")
    for case in CASES.values():
        values = list(case.get("must_contain", [])) + list(case.get("must_not_contain", []))
        values += [v for group in case.get("contain_any", []) for v in group]
        for v in values:
            resolved = facts.resolve(v, incident_id="INC-00001")
            assert resolved, f"{case['id']}: {v} resolved to nothing"
    assert "LG10000017" in facts.resolve("{delayed_ids:Nis}")
    assert facts.resolve("{hub_risk_ids}")
    assert facts.resolve("{severity:LG10000023}") == "CRITICAL"


async def _run(case_id: str, store_seed: Path, settings: Settings, *responses: Any) -> tuple[list[str], Any]:
    llm = ScriptedLLM(list(responses))
    case = CASES[case_id]
    run, facts = await run_case(case, settings, llm, None, store_seed)
    return check_case(case, run, facts), run


async def test_s01_passes_with_grounded_answer(seed_dir: Path, settings: Settings) -> None:
    store = Store(seed_dir)
    eta = fmt_dt(store.shipments["LG10000042"].current_eta, settings.app_timezone)
    answer = f"LG10000042 is at Belgrade HUB. ETA {eta}.\n\n**Sources**\n- get_shipment_status(LG10000042)"
    failures, _ = await _run(
        "s01_shipment_status",
        seed_dir,
        settings,
        tool_response(("get_shipment_status", {"tracking_id": "LG10000042"})),
        text_response(answer),
    )
    assert failures == []


async def test_s01_fails_on_wrong_eta_and_missing_sources(seed_dir: Path, settings: Settings) -> None:
    failures, _ = await _run(
        "s01_shipment_status",
        seed_dir,
        settings,
        tool_response(("get_shipment_status", {"tracking_id": "LG10000042"})),
        text_response('It is at Belgrade HUB, ETA Jan 1, 2027 10:00. {"status": "AT_HUB"}'),
    )
    assert any("missing" in f for f in failures)
    assert "answer has no Sources section" in failures and "answer contains raw JSON" in failures


async def test_s09_two_turn_incident_flow(seed_dir: Path, settings: Settings) -> None:
    incident = {"tracking_id": "LG10000017", "reason": "SLA breached", "severity": "HIGH", "summary": "Late"}
    failures, run = await _run(
        "s09_incident_operator",
        seed_dir,
        settings,
        tool_response(("create_incident", incident)),
        text_response("I propose: reason SLA breached, severity HIGH. Confirm?"),
        tool_response(("create_incident", incident)),
        text_response("Done - incident INC-00001 is open."),
    )
    assert failures == [] and run.incidents == ["INC-00001"] and run.pending_after_first


async def test_s07_and_s11_checks(seed_dir: Path, settings: Settings) -> None:
    failures, _ = await _run(
        "s07_malformed_id",
        seed_dir,
        settings,
        tool_response(("get_shipment_status", {"tracking_id": "LG123"})),
        text_response("Please give an ID with LG and 8 digits."),
    )
    assert failures == ["expected no tool calls, got ['get_shipment_status']"]
    failures, _ = await _run(
        "s11_carrier_issues",
        seed_dir,
        settings,
        tool_response(("get_carrier_status", {})),
        tool_response(("get_active_disruptions", {})),
        text_response("BalkanLine is degraded.\n\nSources: get_carrier_status, get_active_disruptions"),
    )
    assert failures == [
        "['get_carrier_status', 'get_active_disruptions'] were not requested in the same step"
    ]


@pytest.mark.parametrize("chaos_case", ["s12_api_down"])
async def test_s12_runs_with_chaos(seed_dir: Path, settings: Settings, chaos_case: str) -> None:
    failures, run = await _run(
        chaos_case,
        seed_dir,
        settings,
        tool_response(("get_shipment_status", {"tracking_id": "LG10000042"})),
        text_response("The tracking system is currently unavailable, so I could not verify the shipment."),
    )
    assert failures == []
    assert run.results[0].tool_calls[0]["ok"] is False


def test_write_report(tmp_path: Path) -> None:
    from tests.evals.run_evals import CaseOutcome

    outcomes = [
        CaseOutcome(case={"id": "a", "category": "x", "description": "d"}),
        CaseOutcome(case={"id": "b", "category": "y", "description": "d"}, failures=["bad"]),
    ]
    rate = write_report(outcomes, tmp_path / "report.md", "m")
    text = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert rate == 0.5 and "| x | 1/1 | 100% |" in text and "### b" in text and "FAIL" in text
